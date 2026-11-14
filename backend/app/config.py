import os
import secrets
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL

BACKEND_DIR = Path(__file__).resolve().parent.parent
REPO_DIR = BACKEND_DIR.parent

MIN_SECRET_LENGTH = 32
# Values that were shipped in example files or old defaults: never accepted as a production secret.
PLACEHOLDER_SECRETS = {
    "change-me-in-production",
    "change-me-to-a-long-random-string",
    "dev-only-change-me-please-32-bytes-min",
}
# The database password written in .env.docker.example: a deployment that still has it gets a warning.
EXAMPLE_DB_PASSWORD = "change-this-database-password"  # noqa: S105 (a placeholder to detect, not a credential)


class ConfigError(RuntimeError):
    """The process configuration is unsafe or incomplete. Raised at startup, before serving requests."""


class AppConfig(BaseSettings):
    """Process configuration from environment / backend/.env (runtime settings live in the DB)."""

    # An empty variable (KEY= in an env file) means "not set": the default applies.
    model_config = SettingsConfigDict(env_file=str(BACKEND_DIR / ".env"), extra="ignore", env_ignore_empty=True)

    # development: local run, SQLite, demo logins. production: the Docker image. test: pytest.
    app_env: Literal["development", "production", "test"] = "development"

    # Full SQLAlchemy URL. When empty and POSTGRES_HOST is set, the URL is built from the POSTGRES_* parts
    # (so a password with special characters needs no escaping); otherwise local SQLite.
    database_url: str = ""
    postgres_host: str = ""
    postgres_port: int = 5432
    postgres_user: str = "zsp"
    postgres_password: str = ""
    postgres_db: str = "zsp"

    # JWT signing secret (HS256). Empty: read it from jwt_secret_file, created with a random value on first start.
    jwt_secret: str = ""
    jwt_secret_file: str = ""
    jwt_issuer: str = "zain-support-pipeline"
    # A session token lives this long and is renewed while the user stays active, up to session_max_days.
    jwt_expire_minutes: int = 720
    session_max_days: int = 7
    # None: on in production, off elsewhere. The cookie is then only sent over HTTPS.
    cookie_secure: bool | None = None
    bcrypt_rounds: int = 12

    # Brute-force protection on POST /api/auth/login.
    login_max_attempts: int = 5       # wrong passwords before the account is locked
    login_lock_minutes: int = 15
    login_ip_max_attempts: int = 30   # login calls from one address ...
    login_ip_window_s: int = 300      # ... inside this window

    # Public origin(s) of the app, comma separated: used for CORS and the cross-site request check.
    frontend_origin: str = "http://localhost:3000"
    log_level: str = "INFO"
    data_dir: str = str(REPO_DIR / "data")

    # Seed at startup. Teams, routing and the triage prompt are always created when missing.
    seed_demo: bool = False           # + the 3 default staff users and 200 example tickets
    seed_models: bool | None = None   # the sample model rows. None: on in development, off in production
    seed_admin_password: str = ""
    seed_agent_password: str = ""
    seed_team_password: str = ""

    @model_validator(mode="after")
    def _resolve(self) -> "AppConfig":
        if not self.database_url:
            if self.postgres_host:
                self.database_url = URL.create(
                    "postgresql+psycopg", username=self.postgres_user, password=self.postgres_password or None,
                    host=self.postgres_host, port=self.postgres_port, database=self.postgres_db,
                ).render_as_string(hide_password=False)
            else:
                self.database_url = "sqlite:///./zsp.db"
        if self.cookie_secure is None:
            self.cookie_secure = self.is_production
        if self.seed_models is None:
            self.seed_models = not self.is_production
        self.jwt_secret = self._resolve_secret()
        return self

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    @property
    def demo_login(self) -> bool:
        """The login page may offer one-click demo accounts: only with the built-in development passwords."""
        return self.app_env == "development" and not (
            self.seed_admin_password or self.seed_agent_password or self.seed_team_password
        )

    @property
    def allowed_origins(self) -> list[str]:
        return [o.strip().rstrip("/") for o in self.frontend_origin.split(",") if o.strip()]

    @property
    def uses_example_db_password(self) -> bool:
        return self.postgres_password == EXAMPLE_DB_PASSWORD

    @property
    def database_label(self) -> str:
        """The database location without credentials, for logs."""
        return self.database_url.split("@")[-1]

    def _resolve_secret(self) -> str:
        secret = self.jwt_secret.strip()
        if self.is_production and secret and (len(secret) < MIN_SECRET_LENGTH or secret in PLACEHOLDER_SECRETS):
            raise ConfigError(
                f"JWT_SECRET is a placeholder or shorter than {MIN_SECRET_LENGTH} characters. "
                'Generate one: python -c "import secrets; print(secrets.token_urlsafe(48))"'
            )
        if secret and secret not in PLACEHOLDER_SECRETS:
            return secret
        # A placeholder copied from an example file is public knowledge: in development it is ignored.
        # No secret configured: never fall back to a value that is in the source code.
        path = self.jwt_secret_file or ("" if self.is_production else str(BACKEND_DIR / ".jwt_secret"))
        if not path:
            raise ConfigError("Set JWT_SECRET (32+ random characters) or JWT_SECRET_FILE in production.")
        return _read_or_create_secret(Path(path))


def _read_or_create_secret(path: Path) -> str:
    """A random secret kept in a file, so sessions survive a restart. Safe when two processes start at once."""
    try:
        existing = path.read_text(encoding="utf-8").strip()
    except OSError:
        existing = ""
    if len(existing) >= MIN_SECRET_LENGTH:
        return existing
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(secrets.token_urlsafe(48), encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:  # pragma: no cover - not supported on every filesystem
        pass
    try:
        if existing:
            os.replace(tmp, path)  # too short to be ours: replace it
        else:
            try:
                os.link(tmp, path)  # atomic create: the first process wins
            except FileExistsError:
                pass
            except OSError:  # pragma: no cover - filesystem without hard links
                os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    return path.read_text(encoding="utf-8").strip()


@lru_cache
def get_config() -> AppConfig:
    return AppConfig()
