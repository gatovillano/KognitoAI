import asyncio
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

try:
    import core.api_key_model  # noqa: F401 - registra ApiKey en Base de KognitoAI
except Exception:
    pass

from backend import permissions as perms


class _FakeResult:
    def __init__(self, scalar_val=None, rows=None, scalars_list=None):
        self._scalar_val = scalar_val
        self._rows = rows if rows is not None else []
        self._scalars_list = scalars_list if scalars_list is not None else []

    def scalar_one_or_none(self):
        return self._scalar_val

    def scalar(self):
        return self._scalar_val

    def all(self):
        return list(self._rows)

    def scalars(self):
        items = list(self._scalars_list)
        return SimpleNamespace(all=lambda: items)


class _FakeSession:
    def __init__(self, responses):
        self._responses = list(responses)

    async def execute(self, stmt):
        if not self._responses:
            raise AssertionError(f"Unexpected DB execute call: {stmt}")
        return self._responses.pop(0)


def _make_company(owner_id: uuid.UUID, workspace_id=None, name="Equipo Alpha"):
    now = datetime.now(timezone.utc)
    return SimpleNamespace(
        id=uuid.uuid4(),
        account_id=owner_id,
        workspace_id=workspace_id,
        name=name,
        mission="Misión de prueba",
        context_summary="",
        created_at=now,
        updated_at=now,
        agents=[],
    )


def test_role_mapping_and_precedence():
    assert perms.map_workspace_role_to_company_role("owner") == "editor"
    assert perms.map_workspace_role_to_company_role("editor") == "editor"
    assert perms.map_workspace_role_to_company_role("viewer") == "viewer"
    assert perms.map_workspace_role_to_company_role(None) == "viewer"

    assert perms.pick_higher_role("viewer", "editor") == "editor"
    assert perms.pick_higher_role("editor", "viewer") == "editor"
    assert perms.pick_higher_role("owner", "editor") == "owner"
    assert perms.pick_higher_role(None, "viewer") == "viewer"


def test_owner_has_full_access(monkeypatch):
    owner_id = uuid.uuid4()
    company = _make_company(owner_id)

    async def fake_ensure(_db):
        return None

    monkeypatch.setattr(perms, "ensure_company_shares_table", fake_ensure)

    db = _FakeSession([_FakeResult(scalar_val=company)])
    access = asyncio.run(perms.get_company_access(db, company.id, str(owner_id)))
    assert access.role == "owner"
    assert access.access_source == "owner"
    assert access.is_owner
    assert access.can_edit
    assert access.can_share
    assert access.can_delete


def test_workspace_member_inherits_company_access(monkeypatch):
    owner_id = uuid.uuid4()
    member_id = uuid.uuid4()
    ws_id = uuid.uuid4()
    company = _make_company(owner_id, workspace_id=ws_id)

    async def fake_ensure(_db):
        return None

    async def fake_ws_roles(_db, account_uuid):
        assert account_uuid == member_id
        return {ws_id: "editor"}

    monkeypatch.setattr(perms, "ensure_company_shares_table", fake_ensure)
    monkeypatch.setattr(perms, "get_accessible_workspace_roles", fake_ws_roles)

    # 1) company lookup, 2) direct share lookup -> None
    db = _FakeSession([
        _FakeResult(scalar_val=company),
        _FakeResult(scalar_val=None),
    ])
    access = asyncio.run(perms.get_company_access(db, company.id, str(member_id)))
    assert access.role == "editor"
    assert access.access_source == "workspace"
    assert access.can_edit
    assert access.can_share
    assert not access.can_delete


def test_workspace_viewer_cannot_edit_company(monkeypatch):
    owner_id = uuid.uuid4()
    viewer_id = uuid.uuid4()
    ws_id = uuid.uuid4()
    company = _make_company(owner_id, workspace_id=ws_id)

    async def fake_ensure(_db):
        return None

    async def fake_ws_roles(_db, account_uuid):
        return {ws_id: "viewer"}

    monkeypatch.setattr(perms, "ensure_company_shares_table", fake_ensure)
    monkeypatch.setattr(perms, "get_accessible_workspace_roles", fake_ws_roles)

    db = _FakeSession([
        _FakeResult(scalar_val=company),
        _FakeResult(scalar_val=None),
    ])
    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(
            perms.get_company_access(
                db,
                company.id,
                str(viewer_id),
                required_roles=("owner", "editor"),
            )
        )
    assert exc_info.value.status_code == 403


def test_direct_and_workspace_share_picks_highest_role(monkeypatch):
    owner_id = uuid.uuid4()
    collab_id = uuid.uuid4()
    ws_id = uuid.uuid4()
    company = _make_company(owner_id, workspace_id=ws_id)

    async def fake_ensure(_db):
        return None

    async def fake_ws_roles(_db, account_uuid):
        return {ws_id: "viewer"}

    monkeypatch.setattr(perms, "ensure_company_shares_table", fake_ensure)
    monkeypatch.setattr(perms, "get_accessible_workspace_roles", fake_ws_roles)

    # Direct share is editor, workspace is viewer -> effective role editor, source direct+workspace
    db = _FakeSession([
        _FakeResult(scalar_val=company),
        _FakeResult(scalar_val="editor"),
    ])
    access = asyncio.run(perms.get_company_access(db, company.id, str(collab_id)))
    assert access.role == "editor"
    assert access.access_source == "direct+workspace"


def test_unrelated_user_gets_404(monkeypatch):
    owner_id = uuid.uuid4()
    stranger_id = uuid.uuid4()
    ws_id = uuid.uuid4()
    company = _make_company(owner_id, workspace_id=ws_id)

    async def fake_ensure(_db):
        return None

    async def fake_ws_roles(_db, account_uuid):
        return {}

    monkeypatch.setattr(perms, "ensure_company_shares_table", fake_ensure)
    monkeypatch.setattr(perms, "get_accessible_workspace_roles", fake_ws_roles)

    db = _FakeSession([
        _FakeResult(scalar_val=company),
        _FakeResult(scalar_val=None),
    ])
    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(perms.get_company_access(db, company.id, str(stranger_id)))
    assert exc_info.value.status_code == 404


def test_list_accessible_companies_merges_owned_direct_and_workspace(monkeypatch):
    me = uuid.uuid4()
    other_owner = uuid.uuid4()
    ws_shared = uuid.uuid4()

    c_owned = _make_company(me, workspace_id=None, name="Mi Equipo")
    c_direct = _make_company(other_owner, workspace_id=None, name="Compartido Directo")
    c_ws = _make_company(other_owner, workspace_id=ws_shared, name="Equipo de Workspace")

    async def fake_ensure(_db):
        return None

    async def fake_ws_roles(_db, account_uuid):
        return {ws_shared: "viewer"}

    async def fake_ws_members(_db, ws_ids):
        return {ws_shared: {other_owner, me}}

    async def fake_accounts(_db, acc_ids):
        return {
            me: ("me@example.com", "Yo", "me"),
            other_owner: ("owner@example.com", "Owner", "owner"),
        }

    monkeypatch.setattr(perms, "ensure_company_shares_table", fake_ensure)
    monkeypatch.setattr(perms, "get_accessible_workspace_roles", fake_ws_roles)
    monkeypatch.setattr(perms, "_count_workspace_other_members", fake_ws_members)
    monkeypatch.setattr(perms, "_load_accounts_map", fake_accounts)

    db = _FakeSession([
        # 1) direct shares for `me`
        _FakeResult(rows=[(c_direct.id, "editor")]),
        # 2) companies query
        _FakeResult(scalars_list=[c_owned, c_direct, c_ws]),
        # 3) direct share counts per company
        _FakeResult(rows=[(c_direct.id, 1)]),
    ])

    result = asyncio.run(perms.list_accessible_companies_out(db, str(me)))
    by_name = {c.name: c for c in result}

    assert set(by_name.keys()) == {"Mi Equipo", "Compartido Directo", "Equipo de Workspace"}
    assert by_name["Mi Equipo"].access_role == "owner"
    assert by_name["Mi Equipo"].is_shared is False

    assert by_name["Compartido Directo"].access_role == "editor"
    assert by_name["Compartido Directo"].access_source == "direct"
    assert by_name["Compartido Directo"].is_shared is True
    assert by_name["Compartido Directo"].owner_email == "owner@example.com"

    assert by_name["Equipo de Workspace"].access_role == "viewer"
    assert by_name["Equipo de Workspace"].access_source == "workspace"
    assert by_name["Equipo de Workspace"].is_shared is True
    assert by_name["Equipo de Workspace"].workspace_members_count == 1
