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


def test_create_company_creates_empty_team(monkeypatch):
    account_id = uuid.uuid4()
    db = _FakeDB(
        account=SimpleNamespace(id=account_id),
        company=None,
        execute_results=[],
    )
    monkeypatch.setattr(tool_module, "DBSession", lambda _factory: _FakeDBSession(db))

    tool = BoardroomTeamTool(account_id=str(account_id))
    result = asyncio.run(
        tool._arun(
            action="create_company",
            company_name="KAI Studio",
            mission="Construir productos con IA",
            context_summary="Equipo de KAI",
        )
    )

    assert "Empresa/equipo creado" in result
    assert "KAI Studio" in result
    assert "company_id" in result
    assert db.flushed >= 1
    assert len(db.added) == 1
    company = db.added[0]
    assert company.account_id == account_id
    assert company.name == "KAI Studio"
    assert company.mission == "Construir productos con IA"
    assert company.context_summary == "Equipo de KAI"


def test_create_company_uses_name_alias_and_preset(monkeypatch):
    account_id = uuid.uuid4()
    db = _FakeDB(
        account=SimpleNamespace(id=account_id),
        company=None,
        execute_results=[],
    )
    monkeypatch.setattr(tool_module, "DBSession", lambda _factory: _FakeDBSession(db))
    monkeypatch.setattr(tool_module, "PRESETS_AVAILABLE", True)
    monkeypatch.setattr(
        tool_module,
        "COMPANY_PRESETS",
        {
            "demo": {
                "id": "demo",
                "name": "Demo Preset",
                "mission": "Misión preset",
                "agents": [
                    {
                        "name": "Alice",
                        "role_title": "CEO",
                        "department": "Dirección",
                        "system_prompt": "Eres Alice.",
                        "voice_id": "ef_dora",
                        "voice_speed": "1.0",
                        "avatar_color": "#111111",
                        "avatar_emoji": "🤖",
                        "is_moderator": True,
                        "allowed_tools": ["notes"],
                        "sort_order": 0,
                    },
                    {
                        "name": "Bob",
                        "role_title": "CTO",
                        "department": "Ingeniería",
                        "system_prompt": "Eres Bob.",
                        "voice_id": "ef_dora",
                        "voice_speed": "1.0",
                        "avatar_color": "#222222",
                        "avatar_emoji": "⚙️",
                        "is_moderator": False,
                        "allowed_tools": [],
                        "sort_order": 1,
                    },
                ],
            }
        },
    )

    tool = BoardroomTeamTool(account_id=str(account_id))
    result = asyncio.run(
        tool._arun(
            action="create_team",
            name="Equipo KAI",
            preset_id="demo",
        )
    )

    assert "Empresa/equipo creado" in result
    assert "Equipo KAI" in result
    assert "Demo Preset" in result
    assert "Agentes iniciales creados: 2" in result
    # 1 company + 2 agents
    assert len(db.added) == 3
    company = db.added[0]
    assert company.name == "Equipo KAI"
    assert company.mission == "Misión preset"
    agent_names = [getattr(a, "name", None) for a in db.added[1:]]
    assert agent_names == ["Alice", "Bob"]
    assert all(getattr(a, "company_id", None) == company.id for a in db.added[1:])


def test_create_company_requires_name(monkeypatch):
    account_id = uuid.uuid4()
    db = _FakeDB(account=SimpleNamespace(id=account_id), company=None, execute_results=[])
    monkeypatch.setattr(tool_module, "DBSession", lambda _factory: _FakeDBSession(db))

    tool = BoardroomTeamTool(account_id=str(account_id))
    result = asyncio.run(tool._arun(action="create_company", mission="sin nombre"))

    assert "necesito el nombre" in result.lower() or "company_name" in result
    assert db.added == []


def test_create_company_rejects_unknown_preset(monkeypatch):
    account_id = uuid.uuid4()
    db = _FakeDB(account=SimpleNamespace(id=account_id), company=None, execute_results=[])
    monkeypatch.setattr(tool_module, "DBSession", lambda _factory: _FakeDBSession(db))
    monkeypatch.setattr(tool_module, "PRESETS_AVAILABLE", True)
    monkeypatch.setattr(tool_module, "COMPANY_PRESETS", {"startup_tech": {"id": "startup_tech", "name": "Startup", "mission": "", "agents": []}})

    tool = BoardroomTeamTool(account_id=str(account_id))
    result = asyncio.run(tool._arun(action="create_company", company_name="X", preset_id="nope"))

    assert "no existe" in result.lower()
    assert "startup_tech" in result
    assert db.added == []
