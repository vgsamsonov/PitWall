"""
PitWall API — educational multi-tenant SaaS prototype.

Demo API keys (local development only):
  Tenant A / Basic: pitwall-demo-tenant-a-basic
  Tenant B / Pro:   pitwall-demo-tenant-b-pro

For a real deployment, replace demo credentials with securely provisioned secrets.
"""

from __future__ import annotations

import hashlib
import os
import sqlite3
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Generator, Literal

from fastapi import Depends, FastAPI, HTTPException, Security, status
from fastapi.security import APIKeyHeader
from pydantic import BaseModel, ConfigDict, Field

DB_PATH = Path(os.getenv("PITWALL_DB", "pitwall.db"))
PLAN_LIMITS = {"Basic": 3, "Pro": 10}
TYRE_COMPOUNDS = Literal["Soft", "Medium", "Hard"]

DEMO_TOKEN_A = os.getenv(
    "PITWALL_DEMO_TOKEN_A", "pitwall-demo-tenant-a-basic"
)
DEMO_TOKEN_B = os.getenv(
    "PITWALL_DEMO_TOKEN_B", "pitwall-demo-tenant-b-pro"
)

api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def connect_db() -> sqlite3.Connection:
    db = sqlite3.connect(DB_PATH, timeout=10, check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    return db


def init_db() -> None:
    if not DEMO_TOKEN_A.strip() or not DEMO_TOKEN_B.strip() or DEMO_TOKEN_A == DEMO_TOKEN_B:
        raise ValueError("Set two distinct, non-empty demo tokens.")
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    db = connect_db()
    try:
        with db:
            db.execute("PRAGMA journal_mode = WAL")
            db.execute(
                """
                CREATE TABLE IF NOT EXISTS tenants (
                    id INTEGER PRIMARY KEY,
                    name TEXT NOT NULL,
                    plan TEXT NOT NULL CHECK (plan IN ('Basic', 'Pro'))
                )
                """
            )
            db.execute(
                """
                CREATE TABLE IF NOT EXISTS api_keys (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    tenant_id INTEGER NOT NULL,
                    name TEXT NOT NULL,
                    token_hash TEXT NOT NULL UNIQUE,
                    active INTEGER NOT NULL DEFAULT 1,
                    FOREIGN KEY (tenant_id) REFERENCES tenants(id)
                )
                """
            )
            db.execute(
                """
                CREATE TABLE IF NOT EXISTS strategies (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    tenant_id INTEGER NOT NULL,
                    title TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    circuit TEXT NOT NULL,
                    start_tyres TEXT NOT NULL
                        CHECK (start_tyres IN ('Soft', 'Medium', 'Hard')),
                    pit_stop_lap INTEGER NOT NULL CHECK (pit_stop_lap >= 1),
                    second_tyres TEXT NOT NULL
                        CHECK (second_tyres IN ('Soft', 'Medium', 'Hard')),
                    status TEXT NOT NULL DEFAULT 'Draft'
                        CHECK (status IN ('Draft', 'Approved')),
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY (tenant_id) REFERENCES tenants(id)
                )
                """
            )

            # Backward-compatible migration from the earlier demo schema.
            existing_columns = {
                row["name"] for row in db.execute("PRAGMA table_info(strategies)")
            }
            migrations = {
                "circuit": "TEXT NOT NULL DEFAULT 'Unknown'",
                "start_tyres": "TEXT NOT NULL DEFAULT 'Medium'",
                "pit_stop_lap": "INTEGER NOT NULL DEFAULT 20",
                "second_tyres": "TEXT NOT NULL DEFAULT 'Hard'",
            }
            for column, definition in migrations.items():
                if column not in existing_columns:
                    db.execute(
                        f"ALTER TABLE strategies ADD COLUMN {column} {definition}"
                    )

            db.execute(
                "CREATE INDEX IF NOT EXISTS idx_strategies_tenant "
                "ON strategies(tenant_id)"
            )

            db.execute(
                "INSERT OR IGNORE INTO tenants (id, name, plan) VALUES (1, ?, 'Basic')",
                ("Red Apex Racing",),
            )
            db.execute(
                "INSERT OR IGNORE INTO tenants (id, name, plan) VALUES (2, ?, 'Pro')",
                ("Blue Velocity Racing",),
            )
            # Replace only the two demo identities when tokens rotate on restart.
            db.execute(
                "DELETE FROM api_keys WHERE name IN ('Tenant A demo key', 'Tenant B demo key')"
            )
            db.executemany(
                "INSERT INTO api_keys (tenant_id, name, token_hash, active) "
                "VALUES (?, ?, ?, 1)",
                [(1, "Tenant A demo key", hash_token(DEMO_TOKEN_A)),
                 (2, "Tenant B demo key", hash_token(DEMO_TOKEN_B))],
            )
    finally:
        db.close()


def get_db() -> Generator[sqlite3.Connection, None, None]:
    db = connect_db()
    try:
        yield db
    finally:
        db.close()


def get_current_tenant(
    api_key: str | None = Security(api_key_header),
    db: sqlite3.Connection = Depends(get_db),
) -> dict:
    if not api_key:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="API key is required. Set X-API-Key in Swagger Authorize.",
        )

    row = db.execute(
        """
        SELECT t.id, t.name, t.plan
        FROM api_keys AS k
        JOIN tenants AS t ON t.id = k.tenant_id
        WHERE k.token_hash = ? AND k.active = 1
        """,
        (hash_token(api_key),),
    ).fetchone()

    if row is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or inactive API key.",
        )
    return dict(row)


class StrategyCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    circuit: str = Field(min_length=2, max_length=100)
    start_tyres: TYRE_COMPOUNDS
    pit_stop_lap: int = Field(ge=1, le=100, strict=True)
    second_tyres: TYRE_COMPOUNDS


class StrategyOut(BaseModel):
    id: int
    circuit: str
    start_tyres: TYRE_COMPOUNDS
    pit_stop_lap: int
    second_tyres: TYRE_COMPOUNDS
    status: Literal["Draft", "Approved"]
    created_at: str
    updated_at: str


class TenantOut(BaseModel):
    id: int
    name: str
    plan: Literal["Basic", "Pro"]
    strategy_limit: int


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    yield


app = FastAPI(
    title="PitWall API",
    version="1.2.0",
    description=(
        "Multi-tenant F1 sim-racing strategy API. "
        "Authenticate with the X-API-Key header."
    ),
    lifespan=lifespan,
)


def get_strategy_or_404(
    db: sqlite3.Connection, tenant_id: int, strategy_id: int
) -> sqlite3.Row:
    # Tenant ID comes from the validated API key, never from client input.
    row = db.execute(
        """
        SELECT id, circuit, start_tyres, pit_stop_lap, second_tyres,
               status, created_at, updated_at
        FROM strategies
        WHERE id = ? AND tenant_id = ?
        """,
        (strategy_id, tenant_id),
    ).fetchone()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Strategy not found.",
        )
    return row


@app.get("/", tags=["System"])
def root():
    return {"service": "PitWall API", "status": "running", "docs": "/docs"}


@app.get("/health", tags=["System"])
def health():
    return {"status": "ok"}


@app.get("/me", response_model=TenantOut, tags=["Account"])
def get_me(tenant: dict = Depends(get_current_tenant)):
    return {**tenant, "strategy_limit": PLAN_LIMITS[tenant["plan"]]}


@app.post(
    "/strategies",
    response_model=StrategyOut,
    status_code=status.HTTP_201_CREATED,
    tags=["Strategies"],
)
def create_strategy(
    payload: StrategyCreate,
    tenant: dict = Depends(get_current_tenant),
    db: sqlite3.Connection = Depends(get_db),
):
    # Reserve the write lock before reading counts or state. Roll back on errors.
    with db:
        db.execute("BEGIN IMMEDIATE")
        plan_limit = PLAN_LIMITS[tenant["plan"]]
        count = db.execute(
            "SELECT COUNT(*) FROM strategies WHERE tenant_id = ?",
            (tenant["id"],),
        ).fetchone()[0]

        if count >= plan_limit:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    f"{tenant['plan']} plan limit reached: "
                    f"{plan_limit} strategies."
                ),
            )

        now = utc_now()
        cursor = db.execute(
            """
            INSERT INTO strategies
                (tenant_id, title, description, circuit, start_tyres,
                 pit_stop_lap, second_tyres, status, created_at, updated_at)
            VALUES (?, ?, '', ?, ?, ?, ?, 'Draft', ?, ?)
            """,
            (
                tenant["id"],
                f"{payload.circuit} race strategy",
                payload.circuit,
                payload.start_tyres,
                payload.pit_stop_lap,
                payload.second_tyres,
                now,
                now,
            ),
        )
        return dict(get_strategy_or_404(db, tenant["id"], cursor.lastrowid))


@app.get(
    "/strategies",
    response_model=list[StrategyOut],
    tags=["Strategies"],
)
def list_strategies(
    tenant: dict = Depends(get_current_tenant),
    db: sqlite3.Connection = Depends(get_db),
):
    rows = db.execute(
        """
        SELECT id, circuit, start_tyres, pit_stop_lap, second_tyres,
               status, created_at, updated_at
        FROM strategies
        WHERE tenant_id = ?
        ORDER BY id DESC
        """,
        (tenant["id"],),
    ).fetchall()
    return [dict(row) for row in rows]


@app.get(
    "/strategies/{strategy_id}",
    response_model=StrategyOut,
    tags=["Strategies"],
)
def read_strategy(
    strategy_id: int,
    tenant: dict = Depends(get_current_tenant),
    db: sqlite3.Connection = Depends(get_db),
):
    return dict(get_strategy_or_404(db, tenant["id"], strategy_id))


@app.patch(
    "/strategies/{strategy_id}",
    response_model=StrategyOut,
    tags=["Strategies"],
)
def approve_strategy(
    strategy_id: int,
    tenant: dict = Depends(get_current_tenant),
    db: sqlite3.Connection = Depends(get_db),
):
    # Reserve the write lock before reading counts or state. Roll back on errors.
    with db:
        db.execute("BEGIN IMMEDIATE")
        row = get_strategy_or_404(db, tenant["id"], strategy_id)
        if row["status"] == "Approved":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Strategy is already Approved.",
            )

        db.execute(
            """
            UPDATE strategies
            SET status = 'Approved', updated_at = ?
            WHERE id = ? AND tenant_id = ?
            """,
            (utc_now(), strategy_id, tenant["id"]),
        )
        return dict(get_strategy_or_404(db, tenant["id"], strategy_id))


@app.delete(
    "/strategies/{strategy_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["Strategies"],
)
def delete_strategy(
    strategy_id: int,
    tenant: dict = Depends(get_current_tenant),
    db: sqlite3.Connection = Depends(get_db),
):
    # Reserve the write lock before reading counts or state. Roll back on errors.
    with db:
        db.execute("BEGIN IMMEDIATE")
        row = get_strategy_or_404(db, tenant["id"], strategy_id)
        if row["status"] != "Draft":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Only Draft strategies can be deleted.",
            )

        db.execute(
            "DELETE FROM strategies WHERE id = ? AND tenant_id = ?",
            (strategy_id, tenant["id"]),
        )
        return None
