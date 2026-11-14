import time
from collections.abc import Iterator

from sqlalchemy import event, inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import OperationalError
from sqlmodel import Session, SQLModel, create_engine

from .config import get_config

_engine: Engine | None = None


def _make_engine(url: str) -> Engine:
    if url.startswith("sqlite"):
        eng = create_engine(url, connect_args={"check_same_thread": False, "timeout": 30})

        @event.listens_for(eng, "connect")
        def _sqlite_pragmas(dbapi_conn, _rec):  # pragma: no cover - trivial
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA foreign_keys=ON")
            cur.close()

        return eng
    return create_engine(url, pool_pre_ping=True)


def get_engine() -> Engine:
    global _engine
    if _engine is None:
        _engine = _make_engine(get_config().database_url)
    return _engine


def configure_engine(url: str) -> Engine:
    """Swap the engine (tests)."""
    global _engine
    if _engine is not None:
        _engine.dispose()
    _engine = _make_engine(url)
    return _engine


def wait_for_db(timeout_s: float = 60) -> None:
    """Block until the database accepts connections (PostgreSQL may still be starting next to the app)."""
    engine = get_engine()
    if engine.dialect.name == "sqlite":
        return
    deadline = time.monotonic() + timeout_s
    while True:
        try:
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            return
        except OperationalError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(1)


def init_db() -> None:
    from . import models  # noqa: F401  (register tables)

    wait_for_db()
    engine = get_engine()
    SQLModel.metadata.create_all(engine)
    _sync_columns(engine)


# Columns removed from the models that an older database may still have (dropped at startup).
LEGACY_COLUMNS = {"model_configs": ["is_default"]}


def _sync_columns(engine: Engine) -> None:
    """Tiny migration: add columns that are new in the models, drop legacy ones. New columns are nullable."""
    insp = inspect(engine)
    with engine.begin() as conn:
        for table in SQLModel.metadata.sorted_tables:
            if not insp.has_table(table.name):
                continue
            have = {c["name"] for c in insp.get_columns(table.name)}
            for col in table.columns:
                if col.name not in have:
                    conn.execute(text(f"ALTER TABLE {table.name} ADD COLUMN {col.name} {col.type.compile(dialect=engine.dialect)}"))
            for name in LEGACY_COLUMNS.get(table.name, []):
                if name in have:
                    conn.execute(text(f"ALTER TABLE {table.name} DROP COLUMN {name}"))
        if insp.has_table("model_configs"):
            # the offline mock provider was removed; past triages keep its name as history
            conn.execute(text("DELETE FROM model_configs WHERE provider = 'mock'"))


def drop_db() -> None:
    from . import models  # noqa: F401

    SQLModel.metadata.drop_all(get_engine())


def new_session() -> Session:
    return Session(get_engine(), expire_on_commit=False)


def get_session() -> Iterator[Session]:
    with new_session() as session:
        yield session
