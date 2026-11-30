"""FastAPI app: serves the web page and the small JSON API behind it."""
from __future__ import annotations

import time
from collections import defaultdict, deque
from pathlib import Path
from typing import Any, Deque, Dict, Optional

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import gateway, store
from .store import THEME

STATIC_DIR = Path(__file__).parent / "static"
RATE_LIMIT_PER_MIN = 60

app = FastAPI(title="Hearth & Home voice prototype", docs_url=None, redoc_url=None)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
_hits: Dict[str, Deque[float]] = defaultdict(deque)


class TurnIn(BaseModel):
    session_id: str = Field(..., min_length=8, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    text: str = Field("", max_length=500)
    lang_hint: str = Field("hi", max_length=5)
    start: Optional[str] = Field(None, max_length=16)


class ResetIn(BaseModel):
    session_id: str = Field(..., min_length=8, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")


def _rate_limited(request: Request) -> bool:
    """Small per-IP limiter so a public demo cannot burn the webhook quota."""
    ip = request.client.host if request.client else "unknown"
    now = time.monotonic()
    window = _hits[ip]
    while window and now - window[0] > 60:
        window.popleft()
    if len(window) >= RATE_LIMIT_PER_MIN:
        return True
    window.append(now)
    return False


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-store"})


@app.get("/health")
async def health() -> Dict[str, str]:
    return {"status": "ok"}


@app.get("/api/status")
async def api_status() -> Dict[str, Any]:
    return gateway.status()


@app.get("/api/config")
async def api_config() -> Dict[str, Any]:
    return {"business": THEME["business"], "samples": THEME["samples"], "test_cases": THEME["test_cases"],
            "max_turns": THEME["max_turns"]}


@app.post("/api/turn")
async def api_turn(body: TurnIn, request: Request) -> JSONResponse:
    if _rate_limited(request):
        return JSONResponse({"error": "Too many requests, please slow down."}, status_code=429)
    sess = store.get_session(body.session_id, body.lang_hint)
    out = await gateway.respond(sess, body.text.strip(), body.lang_hint, body.start)
    return JSONResponse(out)


@app.post("/api/reset")
async def api_reset(body: ResetIn) -> Dict[str, bool]:
    store.reset_session(body.session_id)
    return {"ok": True}


@app.get("/api/log")
async def api_log() -> Dict[str, Any]:
    return {"calls": store.log_rows()}


@app.get("/api/tickets")
async def api_tickets() -> Dict[str, Any]:
    return {"tickets": [store.public(t) for t in reversed(store.TICKETS)],
            "bookings": [store.public(b) for b in reversed(store.BOOKINGS)],
            "callbacks": [store.public(c) for c in reversed(store.CALLBACKS)]}


@app.get("/api/stats")
async def api_stats() -> Dict[str, Any]:
    return store.stats()


@app.get("/api/summary")
async def api_summary(lang: str = "hi") -> Dict[str, str]:
    """Owner voice summary text; the browser speaks it."""
    s = store.stats()
    key = "en" if lang == "en" else "hi"
    text = THEME["strings"]["summary"][key].format(enq=s["enquiries"], vis=s["bookings"],
                                                   com=s["tickets"], cb=s["callbacks"])
    return {"text": text}
