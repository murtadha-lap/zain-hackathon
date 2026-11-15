import asyncio
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DataError
from sqlmodel import select

from .config import get_config
from .db import init_db, new_session
from .logging_utils import get_logger, setup_logging
from .middleware import ApiGuardMiddleware
from .models import Batch, Ticket
from .routers import (
    auth,
    batches,
    events,
    export,
    health,
    meta,
    models,
    routing,
    settings,
    stats,
    teams,
    telegram,
    tickets,
    users,
)
from .services import ai_review, live
from .services import batches as batch_service
from .services.assignment import distribute_unassigned
from .services.telegram import poller as telegram_poller


def _startup() -> list[int]:
    """Prepare the database. Returns the batches that the previous process left unfinished."""
    from .seed import seed_base

    init_db()
    with new_session() as s:
        seed_base(s, only_if_empty=True)
        # recover work interrupted by a restart
        for t in s.exec(select(Ticket).where(Ticket.status == "processing")).all():
            t.status = "new"
            s.add(t)
        s.commit()
        distribute_unassigned(s)  # routed tickets nobody holds (older data, or a team that had no members)
        s.commit()
        return list(s.exec(select(Batch.id).where(Batch.status.in_(("queued", "running"))).order_by(Batch.id)).all())


def _seed_demo_if_asked() -> None:
    """SEED_DEMO=true: the default staff users and the example tickets, added once."""
    if not get_config().seed_demo:
        return
    from .seed import credentials_report, seed_all

    created, imported = seed_all(demo=True)
    if imported:
        get_logger("main").info("seed: imported %d example tickets", imported)
    report = credentials_report(created)
    if report:
        print(report, flush=True)  # not through the logger: these lines must reach the console once, unmasked


@asynccontextmanager
async def lifespan(app: FastAPI):
    cfg = get_config()
    setup_logging(cfg.log_level)
    log = get_logger("main")
    live.close_streams_on_exit()  # Ctrl+C ends the browsers' event streams, so a restart does not wait for them
    interrupted = _startup()
    _seed_demo_if_asked()
    if cfg.is_production and not cfg.cookie_secure:
        log.warning("COOKIE_SECURE is off: the session cookie is sent over plain HTTP. Turn it on behind HTTPS.")
    if cfg.is_production and cfg.uses_example_db_password:
        log.warning("POSTGRES_PASSWORD is still the example value from .env.docker.example. Change it.")
    log.info("backend started (env=%s, db=%s)", cfg.app_env, cfg.database_label)
    telegram_poller.start()  # idles unless a bot token is saved and the bot is on
    # a batch that was running when the server stopped continues with the tickets it has not answered yet
    async def resume_all() -> None:
        await batch_service.resume_interrupted(interrupted)  # a batch that continues runs its AI review after it
        await ai_review.resume_reviews()  # the AI reviews still pending (also of a batch that could not continue)

    resume = asyncio.create_task(resume_all(), name="resume-batches")
    yield
    resume.cancel()  # stopped again mid-batch: it stays 'running' and continues at the next start
    with suppress(asyncio.CancelledError):
        await resume
    await telegram_poller.stop()


_config = get_config()

app = FastAPI(
    title="Zain support pipeline API",
    version="1.0.0",
    description="Support-ticket triage for an Iraqi mobile wallet. Contract: docs/api-contract.md.",
    lifespan=lifespan,
    # the interactive docs describe every endpoint: development only
    docs_url=None if _config.is_production else "/docs",
    redoc_url=None if _config.is_production else "/redoc",
    openapi_url=None if _config.is_production else "/openapi.json",
)

app.add_middleware(ApiGuardMiddleware, allowed_origins=_config.allowed_origins)
app.add_middleware(
    CORSMiddleware,
    allow_origins=_config.allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)



def _printable(value: object) -> object:
    """Text that can always be encoded as JSON (a lone surrogate in the request cannot)."""
    return value.encode("utf-8", "replace").decode("utf-8") if isinstance(value, str) else value


@app.exception_handler(RequestValidationError)
async def validation_error(_request: Request, exc: RequestValidationError) -> JSONResponse:
    """422 with where and why, but without echoing what was sent: a rejected login must not repeat the password."""
    detail = [
        {"type": e.get("type"), "loc": [_printable(part) for part in e.get("loc", ())], "msg": _printable(e.get("msg", ""))}
        for e in exc.errors()
    ]
    return JSONResponse({"detail": detail}, status_code=422)


@app.exception_handler(DataError)
@app.exception_handler(OverflowError)
async def unstorable_value(_request: Request, _exc: Exception) -> JSONResponse:
    """The database refused a value (a NUL byte in text, a number outside the column's range)."""
    return JSONResponse({"detail": "The request contains a value that cannot be stored or searched"}, status_code=422)


for module in (auth, meta, users, teams, routing, models, settings, telegram, stats, tickets, batches, export, events, health):
    app.include_router(module.router)
