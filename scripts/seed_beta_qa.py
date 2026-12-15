#!/usr/bin/env python3
"""Seed QA beta-local (solo beta-local, nunca prod) para candados T2/T4.

Idempotente por email/nombre. Crea cuentas qa-a/qa-b@beta.local, workspace
WS_A con permiso owner solo para A, formulario FORM_A de A, nodo Neo4j de A
y clave beta QA dedicada (cuota diaria=3) para A.

Uso (dentro del core beta, DB/JWT correctos):
  docker exec -i kognito_beta_core python - < scripts/seed_beta_qa.py > /tmp/beta-qa.env

stdout: SOLO lineas env (TOK_A, TOK_B, WS_A, FORM_A, BETA_KEY_QA, ACC_A, ACC_B)
        -> redirigir a archivo 600 fuera del repo. Nunca pegar en actas/logs.
stderr: resumen redactado (IDs, prefijo de clave, hash[:12], cuota).
Passwords: aleatorias generadas en memoria, hasheadas y descartadas.
"""
import asyncio
import hashlib
import secrets
import sys
import uuid
from datetime import datetime, timezone

sys.path.insert(0, "/app")

from sqlalchemy import select

from core.api_key_model import ApiKey
from core.api_key_service import generate_api_key, hash_api_key
from core.config import settings
from core.database import Account, Form, SessionLocal, Workspace, WorkspacePermission
from knowledge_graph.graph_database import GraphDB
from utils.security import create_access_token, get_password_hash

QA_A_EMAIL = "qa-a@beta.local"
QA_B_EMAIL = "qa-b@beta.local"
WS_NAME = "QA Candado2"
FORM_NAME = "QA Candado2 Form A"
QA_KEY_NAME = "QA candado3/5"
QA_DAILY_QUOTA = 3
KG_DATASET = "IsolationTestQA"
KG_NODE_ID = "qa-node-a"
KG_NODE_NAME = "Secret QA A"


async def _get_or_create_account(db, email: str, name: str) -> Account:
    res = await db.execute(select(Account).where(Account.email == email))
    acc = res.scalar_one_or_none()
    if acc is not None:
        return acc
    acc = Account(
        id=uuid.uuid4(),
        name=name,
        email=email,
        hashed_password=get_password_hash(secrets.token_urlsafe(32)),
        is_active=True,
        is_admin=False,
        forms_enabled=True,
    )
    db.add(acc)
    await db.flush()
    return acc


async def _seed_neo4j_node(account_id: str, workspace_id: str) -> None:
    GraphDB._instance = None
    graph_db = GraphDB(settings.neo4j_uri, settings.neo4j_user, settings.neo4j_password)
    graph_db.connect()
    try:
        await graph_db.execute_query(
            "MATCH (n:Entity {id: $id}) DELETE n", {"id": KG_NODE_ID}
        )
        await graph_db.execute_query(
            "CREATE (n:Entity {id: $id, name: $name, dataset_name: $dataset, "
            "account_id: $acc, workspace_id: $ws})",
            {
                "id": KG_NODE_ID,
                "name": KG_NODE_NAME,
                "dataset": KG_DATASET,
                "acc": account_id,
                "ws": workspace_id,
            },
        )
    finally:
        graph_db.close()
        GraphDB._instance = None


async def _main() -> int:
    async with SessionLocal() as db:
        acc_a = await _get_or_create_account(db, QA_A_EMAIL, "QA A")
        acc_b = await _get_or_create_account(db, QA_B_EMAIL, "QA B")

        res = await db.execute(
            select(Workspace).where(
                Workspace.account_id == acc_a.id, Workspace.name == WS_NAME
            )
        )
        ws = res.scalar_one_or_none()
        if ws is None:
            ws = Workspace(id=uuid.uuid4(), account_id=acc_a.id, name=WS_NAME)
            db.add(ws)
            await db.flush()

        res = await db.execute(
            select(WorkspacePermission).where(
                WorkspacePermission.workspace_id == ws.id,
                WorkspacePermission.account_id == acc_a.id,
            )
        )
        if res.scalar_one_or_none() is None:
            db.add(
                WorkspacePermission(
                    id=uuid.uuid4(),
                    workspace_id=ws.id,
                    account_id=acc_a.id,
                    role="owner",
                )
            )
            await db.flush()

        res = await db.execute(
            select(Form).where(Form.account_id == acc_a.id, Form.name == FORM_NAME)
        )
        form = res.scalar_one_or_none()
        if form is None:
            form = Form(
                id=uuid.uuid4(),
                account_id=acc_a.id,
                name=FORM_NAME,
                description="Formulario QA candado 2 (solo beta-local)",
                schema=[{"id": "f1", "label": "QA", "type": "text", "is_required": False}],
                is_public=False,
                workspace_id=ws.id,
            )
            db.add(form)
            await db.flush()

        # Clave QA dedicada: revocar previas con el mismo nombre y crear fresca
        # (cuota=3, uso=0) para que el texto plano se conozca una sola vez.
        res = await db.execute(
            select(ApiKey).where(
                ApiKey.account_id == acc_a.id, ApiKey.name == QA_KEY_NAME
            )
        )
        for old in res.scalars().all():
            old.is_active = False
            old.is_revoked = True
        await db.flush()

        plain_key = generate_api_key()
        hashed = hash_api_key(plain_key)
        db.add(
            ApiKey(
                id=uuid.uuid4(),
                name=QA_KEY_NAME,
                hashed_key=hashed,
                account_id=acc_a.id,
                daily_quota=QA_DAILY_QUOTA,
                daily_usage=0,
                usage_date=datetime.now(timezone.utc).date(),
                is_active=True,
                is_revoked=False,
            )
        )
        await db.commit()

        acc_a_id, acc_b_id = str(acc_a.id), str(acc_b.id)
        ws_id, form_id = str(ws.id), str(form.id)

    await _seed_neo4j_node(acc_a_id, ws_id)

    tok_a = create_access_token({"sub": acc_a_id})
    tok_b = create_access_token({"sub": acc_b_id})

    print(f"TOK_A={tok_a}")
    print(f"TOK_B={tok_b}")
    print(f"WS_A={ws_id}")
    print(f"FORM_A={form_id}")
    print(f"BETA_KEY_QA={plain_key}")
    print(f"ACC_A={acc_a_id}")
    print(f"ACC_B={acc_b_id}")

    prefix = plain_key[:12]
    h12 = hashlib.sha256(plain_key.encode()).hexdigest()[:12]
    print(
        f"SEED_OK acc_a={acc_a_id} acc_b={acc_b_id} ws_a={ws_id} form_a={form_id} "
        f"key_prefix={prefix}... key_hash12={h12} daily_quota={QA_DAILY_QUOTA} "
        f"kg_dataset={KG_DATASET} kg_node={KG_NODE_NAME}",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(_main()))
