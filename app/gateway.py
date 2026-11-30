"""Gateway: try the hosted webhook first, fall back to the built-in agent.

Rules:
  * WEBHOOK_URL empty or invalid  -> backup agent, no network call.
  * Webhook slow (>4 s), down, non-200, bad JSON or empty reply -> backup agent for that turn.
  * After a failure the webhook is skipped for a short cool-down so every turn does not wait 4 s.
  * Whatever comes back is normalised to one response shape; unknown card types are kept as-is.
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from typing import Any, Dict, List, Optional

import httpx

from . import fallback_agent, store
from .store import Session

log = logging.getLogger("gateway")

TIMEOUT_SECONDS = 4.0
COOLDOWN_SECONDS = 30.0
_down_until = 0.0
_last_error: Optional[str] = None


def webhook_url() -> str:
    url = os.getenv("WEBHOOK_URL", "").strip().rstrip("/")
    return url if url.startswith(("http://", "https://")) else ""


def status() -> Dict[str, Any]:
    configured = bool(webhook_url())
    live = configured and time.monotonic() >= _down_until
    return {"mode": "live" if live else "offline", "webhook_configured": configured}


def normalise(data: Any) -> Optional[Dict[str, Any]]:
    """Coerce a webhook payload into the response shape. Returns None if there is no usable reply."""
    if not isinstance(data, dict):
        return None
    reply = data.get("reply_text")
    if not isinstance(reply, str) or not reply.strip():
        return None
    cards = [c for c in (data.get("cards") or []) if isinstance(c, dict) and isinstance(c.get("type"), str)]
    audio = data.get("reply_audio_b64")
    return {"reply_text": reply.strip(),
            "reply_audio_b64": audio if isinstance(audio, str) and audio else None,
            "intent": str(data["intent"]) if data.get("intent") else None,
            "state": str(data["state"]) if data.get("state") else None,
            "cards": cards,
            "end": bool(data.get("end", False))}


async def _call_webhook(url: str, sess: Session, text: str, lang_hint: str) -> Dict[str, Any]:
    headers = {"Content-Type": "application/json"}
    token = os.getenv("DEMO_TOKEN", "").strip()
    if token:
        headers["X-Demo-Token"] = token
    body = {"session_id": sess.sid, "text": text, "lang_hint": lang_hint}
    async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS) as client:
        resp = await client.post(url + "/demo/turn", json=body, headers=headers)
    resp.raise_for_status()
    out = normalise(resp.json())
    if out is None:
        raise ValueError("webhook returned no reply_text")
    return out


async def respond(sess: Session, text: str, lang_hint: str = "hi", start: Optional[str] = None) -> Dict[str, Any]:
    """Produce the next agent reply for a session, in live or offline mode."""
    global _down_until, _last_error
    sess.turns += 1
    out: Optional[Dict[str, Any]] = None
    mode = "offline"
    url = webhook_url()
    if start == "outbound":
        out = fallback_agent.start_outbound(sess)  # the opener is always local; see README
    elif url and not sess.local_only and time.monotonic() >= _down_until:
        try:
            out = await asyncio.wait_for(_call_webhook(url, sess, text, lang_hint), TIMEOUT_SECONDS + 0.5)
            mode = "live"
            _last_error = None
            store.absorb_cards(sess, out["cards"])
        except Exception as exc:  # any failure: timeout, DNS, 401/403/429/5xx, bad JSON
            _down_until = time.monotonic() + COOLDOWN_SECONDS
            _last_error = type(exc).__name__
            log.warning("webhook failed (%s); using backup agent for %.0fs", _last_error, COOLDOWN_SECONDS)
            out = None
    if out is None:
        out = fallback_agent.handle(sess, text)
    out["mode"] = mode
    store.record_turn(sess, text, out, mode)
    return out
