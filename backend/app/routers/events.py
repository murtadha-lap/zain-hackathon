from fastapi import APIRouter, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse

from ..db import new_session
from ..deps import get_current_user
from ..services import live

router = APIRouter(prefix="/api", tags=["events"])


def _authenticate(request: Request) -> list[tuple[bytes, bytes]]:
    """The same check as every staff endpoint (401 when it fails). Returns the renewed session cookie, if any.

    It uses its own short database session: one from Depends would stay open for as long as the stream does,
    and a few open tabs would use up the connection pool.
    """
    probe = Response()
    with new_session() as s:
        get_current_user(request, probe, s)
    return [(name, value) for name, value in probe.raw_headers if name == b"set-cookie"]


@router.get(
    "/events",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {}}, "description": "Server-Sent Events, see services/live.py"}},
)
async def events(request: Request):
    """Live updates for the signed-in person's browser: which data changed, so the pages reload it."""
    cookies = await run_in_threadpool(_authenticate, request)
    response = StreamingResponse(
        live.stream(),
        media_type="text/event-stream",
        headers={
            # no-transform: the Next.js proxy would gzip the stream and hold the events back in its buffer
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",  # the same for nginx in front of the app
        },
    )
    response.raw_headers.extend(cookies)
    return response
