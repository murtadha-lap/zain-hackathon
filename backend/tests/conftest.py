import os
import sys
import tempfile
from pathlib import Path

_TMP = tempfile.mkdtemp(prefix="zsp-test-")
# SQLite by default. CI also runs the suite on PostgreSQL: TEST_DATABASE_URL=postgresql+psycopg://...
# (the tests drop and recreate every table, so point it at a throwaway database).
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL") or f"sqlite:///{Path(_TMP, 'test.db').as_posix()}"
os.environ["APP_ENV"] = "test"
os.environ["JWT_SECRET"] = "test-secret-test-secret-test-secret-32"
os.environ["BCRYPT_ROUNDS"] = "4"  # the lowest cost bcrypt allows: hashing is not what these tests measure
for _name in ("ANTHROPIC_API_KEY", "POSTGRES_HOST", "SEED_DEMO", "SEED_MODELS", "COOKIE_SECURE", "FRONTEND_ORIGIN",
              "SEED_ADMIN_PASSWORD", "SEED_AGENT_PASSWORD", "SEED_TEAM_PASSWORD", "JWT_EXPIRE_MINUTES"):
    os.environ.pop(_name, None)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.db import drop_db, init_db, new_session  # noqa: E402
from app.main import app  # noqa: E402
from app.seed import seed_base, seed_users  # noqa: E402

REPO = Path(__file__).resolve().parent.parent.parent


@pytest.fixture(autouse=True)
def keyword_models(monkeypatch):
    """No GPU in tests: the seeded local (vLLM) models answer with the offline keyword classifier.

    Tests that need other behaviour patch pipeline.get_provider again; the later patch wins.
    """
    from app.services import batches, pipeline
    from tests.mock_provider import MockProvider

    real = pipeline.get_provider
    monkeypatch.setattr(pipeline, "get_provider", lambda cfg: MockProvider(cfg) if cfg.provider == "vllm" else real(cfg))
    # no vLLM server or API keys in tests: skip the reachability check before a batch
    monkeypatch.setattr(batches, "model_problem", lambda model: None)


@pytest.fixture(autouse=True)
def fresh_login_limiter():
    """Every test starts with an empty per-address sign-in counter."""
    from app.security import login_limiter

    login_limiter.reset()


@pytest.fixture()
def db():
    drop_db()
    init_db()
    with new_session() as s:
        seed_base(s)
        seed_users(s)
    yield


@pytest.fixture()
def client(db):
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def login():
    """login(email, password) -> TestClient with its own cookie jar."""
    clients = []

    def _login(email: str, password: str) -> TestClient:
        c = TestClient(app)
        r = c.post("/api/auth/login", json={"email": email, "password": password})
        assert r.status_code == 200, r.text
        clients.append(c)
        return c

    yield _login
    for c in clients:
        c.close()
