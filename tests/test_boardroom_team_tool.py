import asyncio
import uuid
from types import SimpleNamespace

from skills.boardroom_team_skill.scripts import boardroom_team_tool as tool_module
from skills.boardroom_team_skill.scripts.boardroom_team_tool import (
    BoardroomTeamInput,
    BoardroomTeamTool,
)


class _FakeResult:
    def __init__(self, *, all_value=None, scalar_value=None, one_or_none=None):
        self._all = all_value or []
        self._scalar = scalar_value
        self._one_or_none = one_or_none

    def scalars(self):
        return self

    def all(self):
        return self._all

    def scalar(self):
        return self._scalar

    def scalar_one_or_none(self):
        return self._one_or_none


class _FakeDB:
    def __init__(self, *, account, company, execute_results):
        self.account = account
        self.company = company
        self.execute_results = list(execute_results)
        self.added = []
        self.flushed = 0

    async def get(self, model, pk):
        if model is tool_module.Account:
            return self.account
        if model is tool_module.BoardroomCompany:
            return self.company if str(pk) == str(self.company.id) else None
        return None

    async def execute(self, _stmt):
        if not self.execute_results:
            raise AssertionError("execute() llamado más veces de las esperadas")
        return self.execute_results.pop(0)

    def add(self, obj):
        self.added.append(obj)

    async def flush(self):
        self.flushed += 1
        for obj in self.added:
            if getattr(obj, "id", None) is None:
                obj.id = uuid.uuid4()


class _FakeDBSession:
    def __init__(self, db):
        self.db = db

    async def __aenter__(self):
        return self.db

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        return False


def test_input_accepts_same_fields_as_agent_create():
    from extensions.kogniboard.backend.schemas import AgentCreate

    input_fields = set(BoardroomTeamInput.model_fields)
    agent_fields = set(AgentCreate.model_fields)
    assert agent_fields.issubset(input_fields)


def test_create_agent_uses_same_parameters(monkeypatch):
    account_id = uuid.uuid4()
    company = SimpleNamespace(
        id=uuid.uuid4(),
        account_id=account_id,
        name="Acme",
        workspace_id=None,
    )
    db = _FakeDB(
        account=SimpleNamespace(id=account_id),
        company=company,
        execute_results=[
            _FakeResult(one_or_none=None),  # no duplicado
            _FakeResult(scalar_value=4),  # último sort_order
        ],
    )

    monkeypatch.setattr(tool_module, "DBSession", lambda _factory: _FakeDBSession(db))

    tool = BoardroomTeamTool(account_id=str(account_id))
    result = asyncio.run(
        tool._arun(
            action="create_agent",
            company_id=str(company.id),
            name="Sofía",
            role_title="CTO / Arquitecta de Software",
            department="Ingeniería",
            system_prompt="Eres Sofía, CTO senior. Evalúas arquitectura, riesgos y viabilidad técnica.",
            voice_id="es-MX-JorgeNeural",
            voice_speed="1.05",
            avatar_color="#0ea5e9",
            avatar_emoji="⚙️",
            allowed_tools=["notes", "tasks"],
            is_moderator=False,
            is_active=True,
        )
    )

    assert "Nuevo rol creado" in result
    assert "Sofía" in result
    assert "Acme" in result
    assert db.flushed == 1
    assert len(db.added) == 1

    agent = db.added[0]
    assert agent.company_id == company.id
    assert agent.name == "Sofía"
    assert agent.role_title == "CTO / Arquitecta de Software"
    assert agent.department == "Ingeniería"
    assert agent.voice_id == "es-MX-JorgeNeural"
    assert agent.voice_speed == "1.05"
    assert agent.avatar_color == "#0ea5e9"
    assert agent.avatar_emoji == "⚙️"
    assert agent.allowed_tools == ["notes", "tasks"]
    assert agent.sort_order == 5


def test_create_agent_requires_name_cargo_and_prompt(monkeypatch):
    account_id = uuid.uuid4()
    company = SimpleNamespace(
        id=uuid.uuid4(),
        account_id=account_id,
        name="Acme",
        workspace_id=None,
    )
    db = _FakeDB(account=SimpleNamespace(id=account_id), company=company, execute_results=[])
    monkeypatch.setattr(tool_module, "DBSession", lambda _factory: _FakeDBSession(db))

    tool = BoardroomTeamTool(account_id=str(account_id))
    result = asyncio.run(
        tool._arun(action="create_agent", company_id=str(company.id), name="Sofía")
    )

    assert "role_title" in result
    assert "system_prompt" in result
    assert db.added == []
