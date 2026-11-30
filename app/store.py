"""In-memory state for the demo: sessions, tickets, bookings, callbacks.

Nothing here touches a database or the network. Everything is lost on restart,
which is intentional for a demo. Seed data is fictional and comes from theme.json.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

THEME: Dict[str, Any] = json.loads((Path(__file__).parent / "theme.json").read_text(encoding="utf-8"))
IST = timezone(timedelta(hours=5, minutes=30))
MAX_SESSIONS = 300

FAKE_NAMES = ["Anaya Kapoor", "Vikram Nair", "Isha Menon", "Farhan Qureshi", "Pooja Bhatt",
              "Arjun Pillai", "Kavya Reddy", "Dev Malhotra", "Tanvi Joshi", "Imran Sheikh"]


def now_ist() -> datetime:
    return datetime.now(IST)


@dataclass
class Session:
    sid: str
    name: str
    started: datetime
    lang: str = "hi"
    state: str = "IDLE"
    intent: Optional[str] = None
    slots: Dict[str, Any] = field(default_factory=dict)
    turns: int = 0
    fails: int = 0
    en_streak: int = 0
    intents: List[str] = field(default_factory=list)
    transcript: List[Dict[str, str]] = field(default_factory=list)
    ticket_ids: List[str] = field(default_factory=list)
    booking_ids: List[str] = field(default_factory=list)
    callback_ids: List[str] = field(default_factory=list)
    opted_out: bool = False
    escalated: bool = False
    ended: bool = False
    local_only: bool = False
    sample: bool = False
    last_mode: str = "offline"

    def status(self) -> str:
        if self.opted_out:
            return "Opted out"
        if self.escalated:
            return "Escalated to human"
        if self.ticket_ids:
            return "Ticket created"
        if self.booking_ids:
            return "Visit booked"
        if self.callback_ids:
            return "Callback queued"
        return "Completed" if self.ended else "In progress"


SESSIONS: Dict[str, Session] = {}
TICKETS: List[Dict[str, Any]] = []
BOOKINGS: List[Dict[str, Any]] = []
CALLBACKS: List[Dict[str, Any]] = []
_counters = {"ticket": 0, "booking": 0, "callback": 0, "name": 0}


def _next_id(kind: str) -> str:
    _counters[kind] += 1
    return "%s-%04d" % (THEME["prefixes"][kind], _counters[kind])


def get_session(sid: str, lang_hint: str = "hi") -> Session:
    sess = SESSIONS.get(sid)
    if sess is None:
        if len(SESSIONS) >= MAX_SESSIONS:  # evict the oldest non-sample session
            for key, old in list(SESSIONS.items()):
                if not old.sample:
                    del SESSIONS[key]
                    break
        name = FAKE_NAMES[_counters["name"] % len(FAKE_NAMES)]
        _counters["name"] += 1
        sess = Session(sid=sid, name=name, started=now_ist(), lang="en" if lang_hint == "en" else "hi")
        SESSIONS[sid] = sess
    return sess


def reset_session(sid: str) -> None:
    SESSIONS.pop(sid, None)


def mask(contact: Optional[str]) -> str:
    if not contact:
        return "-"
    digits = "".join(ch for ch in contact if ch.isdigit())
    if len(digits) == 10:
        return "%sXXXXXX%s" % (digits[:2], digits[-2:])
    return "XXXX%s" % digits[-2:] if len(digits) > 2 else "-"


def add_ticket(sess: Optional[Session], category: str, contact: Optional[str], status: str = "Open",
               source: str = "backup") -> Dict[str, Any]:
    ticket = {"type": "ticket", "ticket_id": _next_id("ticket"), "category": category, "status": status,
              "created": now_ist().isoformat(timespec="minutes"), "source": source, "_contact": contact}
    TICKETS.append(ticket)
    if sess:
        sess.ticket_ids.append(ticket["ticket_id"])
    return public(ticket)


def add_booking(sess: Optional[Session], showroom: str, when: str, status: str = "Confirmed",
                source: str = "backup", name: Optional[str] = None) -> Dict[str, Any]:
    booking = {"type": "booking", "booking_id": _next_id("booking"), "showroom": showroom, "when": when,
               "status": status, "source": source}
    if name:
        booking["name"] = name
    BOOKINGS.append(booking)
    if sess:
        sess.booking_ids.append(booking["booking_id"])
    return public(booking)


def add_callback(sess: Optional[Session], reason: str, source: str = "backup") -> Dict[str, Any]:
    callback = {"type": "callback", "callback_id": _next_id("callback"), "reason": reason,
                "eta": "10 minutes", "status": "Queued", "source": source}
    CALLBACKS.append(callback)
    if sess:
        sess.callback_ids.append(callback["callback_id"])
    return public(callback)


def public(record: Dict[str, Any]) -> Dict[str, Any]:
    """Copy of a record that is safe to send to the browser (contact numbers masked)."""
    out = {k: v for k, v in record.items() if not k.startswith("_")}
    if "_contact" in record:
        out["contact"] = mask(record["_contact"])
    return out


def find_ticket(ticket_id: str) -> Optional[Dict[str, Any]]:
    return next((t for t in TICKETS if t["ticket_id"].upper() == ticket_id.upper()), None)


def find_booking(booking_id: str) -> Optional[Dict[str, Any]]:
    return next((b for b in BOOKINGS if b["booking_id"].upper() == booking_id.upper()), None)


def find_tickets_by_contact(digits: str) -> List[Dict[str, Any]]:
    return [t for t in TICKETS if t.get("_contact") and t["_contact"].endswith(digits[-10:])]


def absorb_cards(sess: Session, cards: List[Dict[str, Any]]) -> None:
    """Mirror tickets/bookings/callbacks returned by a live agent so the dashboard tabs show them."""
    for card in cards:
        kind = card.get("type")
        if kind == "ticket" and card.get("ticket_id") and not find_ticket(str(card["ticket_id"])):
            TICKETS.append({"type": "ticket", "ticket_id": str(card["ticket_id"]),
                            "category": card.get("category", "-"), "status": card.get("status", "Open"),
                            "created": now_ist().isoformat(timespec="minutes"), "source": "live", "_contact": None})
            sess.ticket_ids.append(str(card["ticket_id"]))
        elif kind == "booking" and card.get("booking_id") and not find_booking(str(card["booking_id"])):
            BOOKINGS.append({"type": "booking", "booking_id": str(card["booking_id"]),
                             "showroom": card.get("showroom", "-"), "when": card.get("when", "-"),
                             "status": card.get("status", "Confirmed"), "source": "live"})
            sess.booking_ids.append(str(card["booking_id"]))
        elif kind == "callback":
            cid = str(card.get("callback_id") or "live-%d" % int(time.time() * 1000))
            if not any(c["callback_id"] == cid for c in CALLBACKS):
                CALLBACKS.append({"type": "callback", "callback_id": cid, "reason": card.get("reason", "-"),
                                  "eta": card.get("eta", "10 minutes"), "status": card.get("status", "Queued"),
                                  "source": "live"})
                sess.callback_ids.append(cid)


def record_turn(sess: Session, user_text: str, out: Dict[str, Any], mode: str) -> None:
    """Append a finished turn to the transcript and the per-session intent history."""
    sess.last_mode = mode
    sess.transcript.append({"role": "user", "text": user_text})
    sess.transcript.append({"role": "agent", "text": out.get("reply_text", "")})
    intent = out.get("intent")
    if intent and (not sess.intents or sess.intents[-1] != intent):
        sess.intents.append(intent)
    if out.get("end"):
        sess.ended = True


def log_rows() -> List[Dict[str, Any]]:
    rows = []
    for sess in SESSIONS.values():
        rows.append({"session_id": sess.sid[:8], "name": sess.name, "time": sess.started.strftime("%d %b, %I:%M %p"),
                     "_ts": sess.started.timestamp(), "turns": sess.turns,
                     "intent": (sess.intents[-1] if sess.intents else "-"), "status": sess.status(),
                     "mode": sess.last_mode, "sample": sess.sample, "final_state": sess.state,
                     "transcript": sess.transcript[-60:]})
    rows.sort(key=lambda r: r["_ts"], reverse=True)
    for row in rows:
        row.pop("_ts")
    return rows


def stats() -> Dict[str, Any]:
    sessions = list(SESSIONS.values())
    total = len(sessions)
    avg = round(sum(s.turns for s in sessions) / total, 1) if total else 0
    return {"sessions": total, "tickets": len(TICKETS), "bookings": len(BOOKINGS), "callbacks": len(CALLBACKS),
            "avg_turns": avg, "opt_outs": sum(1 for s in sessions if s.opted_out),
            "enquiries": sum(1 for s in sessions if "enquiry" in s.intents)}


def seed() -> None:
    """Fill the dashboard with fictional sample rows so it is not empty on first load."""
    data = THEME["sample_data"]
    now = now_ist()
    for index, row in enumerate(data["calls"]):
        sess = Session(sid="sample-%d-00000000" % index, name=row["name"],
                       started=now - timedelta(minutes=row["minutes_ago"]), turns=row["turns"],
                       intents=[row["intent"]], sample=True, ended=True)
        SESSIONS[sess.sid] = sess
    for row in data["tickets"]:
        ticket = add_ticket(None, row["category"], row["contact"], row["status"], source="sample")
        if row["category"] == "damaged":
            next(s for s in SESSIONS.values() if s.name == "Rohan Das").ticket_ids.append(ticket["ticket_id"])
    for row in data["bookings"]:
        when = (now + timedelta(days=row["days_ahead"])).strftime("%Y-%m-%d") + " " + row["time"]
        booking = add_booking(None, row["showroom"], when, source="sample")
        next(s for s in SESSIONS.values() if s.name == "Meera Iyer").booking_ids.append(booking["booking_id"])


seed()
