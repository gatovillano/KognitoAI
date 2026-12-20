import asyncio
import uuid

from sqlalchemy.exc import OperationalError

from backend.models import BoardroomChatThread, BoardroomDirectMessage
from backend.orchestrator import _is_deadlock_error, _persist_direct_message


class _DeadlockOrig(Exception):
    pgcode = "40P01"


def _deadlock():
    return OperationalError("INSERT INTO boardroom_direct_messages ...", {}, _DeadlockOrig())


class FakeSession:
    """Falla `commit` con deadlock las primeras N veces y luego confirma."""

    def __init__(self, failures=0):
        self.failures = failures
        self.added = []
        self.rollbacks = 0
        self.commits = 0

    def add(self, obj):
        self.added.append(obj)

    async def commit(self):
        self.commits += 1
        if self.failures > 0:
            self.failures -= 1
            raise _deadlock()

    async def rollback(self):
        self.rollbacks += 1

    async def refresh(self, obj):
        if getattr(obj, "id", None) is None:
            obj.id = uuid.uuid4()


def _msg():
    return BoardroomDirectMessage(
        company_id=uuid.uuid4(),
        agent_id=uuid.uuid4(),
        thread_id=uuid.uuid4(),
        speaker_agent_id=uuid.uuid4(),
        account_id=uuid.uuid4(),
        role="agent",
        content="respuesta del agente",
        artifact_markdown="# Acta",
    )


def test_deadlock_error_detection():
    assert _is_deadlock_error(_deadlock())
    other = OperationalError("INSERT ...", {}, Exception("connection refused"))
    assert not _is_deadlock_error(other)


def test_persist_retries_after_deadlock_and_preserves_message():
    db = FakeSession(failures=2)
    original = _msg()

    saved = asyncio.run(_persist_direct_message(db, original))

    assert db.rollbacks == 2
    assert db.added[-1] is saved
    assert saved.content == "respuesta del agente"
    assert saved.artifact_markdown == "# Acta"
    assert saved.role == "agent"
    assert saved.company_id == original.company_id
    assert saved.thread_id == original.thread_id


def test_persist_raises_after_exhausting_deadlock_retries():
    db = FakeSession(failures=10)

    async def run():
        await _persist_direct_message(db, _msg(), attempts=3)

    try:
        asyncio.run(run())
    except OperationalError:
        pass
    else:  # pragma: no cover
        raise AssertionError("debió propagar el deadlock agotados los reintentos")
    assert db.commits == 3


def test_persist_does_not_retry_non_deadlock_errors():
    class BoomSession(FakeSession):
        async def commit(self):
            raise OperationalError("INSERT ...", {}, Exception("duplicate key"))

    db = BoomSession()

    async def run():
        await _persist_direct_message(db, _msg())

    try:
        asyncio.run(run())
    except OperationalError:
        pass
    else:  # pragma: no cover
        raise AssertionError("debió propagar el error no reintentable")
    assert db.rollbacks == 1


def test_thread_touch_commits_separately_after_message():
    db = FakeSession(failures=0)
    thread = BoardroomChatThread(
        company_id=uuid.uuid4(), agent_id=uuid.uuid4(), account_id=uuid.uuid4(), title="t"
    )
    old_updated = thread.updated_at

    saved = asyncio.run(_persist_direct_message(db, _msg(), touch_thread=thread))

    assert saved is not None
    # 1 commit del mensaje + 1 commit separado del toque al hilo
    assert db.commits == 2
    assert thread.updated_at != old_updated
