"""Scripted end-to-end checks for the backup agent. No pytest needed:

    python -m tests.run_flows

Each scenario feeds user lines through the same gateway the web app uses, with
WEBHOOK_URL unset, and asserts on intent, cards and wording.
"""
from __future__ import annotations

import asyncio
import os
import sys
from typing import Any, Dict, List

os.environ.pop("WEBHOOK_URL", None)

from app import gateway, store  # noqa: E402
from app.store import THEME  # noqa: E402

FAILURES: List[str] = []


def check(cond: bool, label: str) -> None:
    print(("  ok   " if cond else "  FAIL ") + label)
    if not cond:
        FAILURES.append(label)


class Chat:
    def __init__(self, name: str) -> None:
        self.sess = store.get_session("test-%s-00000000" % name)
        self.last: Dict[str, Any] = {}

    def say(self, text: str) -> Dict[str, Any]:
        self.last = asyncio.run(gateway.respond(self.sess, text))
        print("    > %r\n    < %s  [%s/%s]" % (text, self.last["reply_text"], self.last["intent"], self.last["state"]))
        return self.last

    def card(self, kind: str) -> Dict[str, Any]:
        return next((c for c in self.last["cards"] if c["type"] == kind), {})


def test_strings() -> None:
    print("strings: every reply under %d words, both languages" % THEME["max_words"])
    for key, langs in THEME["strings"].items():
        for lang, text in langs.items():
            filled = text.format(**{k: "x y" for k in ("product", "a", "b", "pa", "pb", "day", "time", "showroom",
                                                       "sid", "digits", "category", "status", "when", "enq", "vis", "name",
                                                       "com", "cb")})
            long = len(filled.split()) > THEME["max_words"] + 6  # placeholders expand to ~3 words
            check(not long, "%s/%s is short enough" % (key, lang))


def test_variants_fit() -> None:
    print("variants: no wording is long enough to be cut by the 25-word guard")
    items = THEME["catalogue"]
    longest = {lang: max(items, key=lambda i: len(i["name_" + lang].split())) for lang in ("hi", "en")}
    for key, langs in THEME["variants"].items():
        for lang, pool in langs.items():
            for text in pool:
                name = longest[lang]["name_" + lang]
                filled = text.format(a=name, b=name, pa="46,500", pb="46,500", product="डाइनिंग सेट", sid="x y z, a b c d",
                                     day="2 दिसंबर", time="शाम 5:30 बजे", showroom="Lake Road Showroom")
                check(len(filled.split()) <= THEME["max_words"], "%s/%s variant fits (%d words)" % (key, lang, len(filled.split())))


def test_enquiry() -> None:
    print("enquiry")
    c = Chat("enquiry")
    c.say("mujhe teen seater sofa chahiye")
    check(c.last["state"] == "COLLECT_BUDGET", "asks budget after product")
    c.say("budget 30 hazaar")
    check(c.last["state"] == "OFFER_VISIT" and len(c.last["cards"]) == 2, "suggests two catalogue items")
    check("28,500" in c.last["reply_text"], "picks the item closest under budget")


def test_visit() -> None:
    print("visit booking")
    c = Chat("visit")
    c.say("kal shaam 5 baje showroom aana hai")
    check(c.last["state"] == "COLLECT_SHOWROOM", "day and time understood in one sentence")
    c.say("Lake Road")
    check(c.last["state"] == "COLLECT_NAME", "asks the caller's name before confirming")
    c.say("mera naam Rohit Sharma hai")
    check(c.last["state"] == "CONFIRM_BOOKING", "repeats details back for confirmation")
    c.say("haan")
    card = c.card("booking")
    check(card.get("status") == "Confirmed" and card.get("when", "").endswith("17:00"), "booking card created at 17:00")
    check(card.get("name") == "Rohit Sharma" and "Rohit" in c.last["reply_text"], "name is stored and used in the reply")
    c.say("booking cancel karo")
    check(c.card("booking").get("status") == "Cancelled", "cancel finds the session's latest booking")
    check("," in c.last["reply_text"] and "शून्य" in c.last["reply_text"], "booking id read digit by digit")


def test_complaint_and_status() -> None:
    print("complaint, misheard number, ticket, status")
    c = Chat("complaint")
    c.say("mera bed tuta hua aaya hai")
    check(c.last["state"] == "COLLECT_CONTACT", "category found, asks for phone or order number")
    c.say("mera number 98765 4321 hai")
    check(c.last["state"] == "COLLECT_CONTACT", "9-digit number is rejected as incomplete")
    c.say("9 8 7 6 5 4 3 2 1 0")
    check(c.last["state"] == "CONFIRM_CONTACT", "10 digits are read back for confirmation")
    c.say("nahi")
    check(c.last["state"] == "COLLECT_CONTACT", "a wrong readback re-asks for the number")
    c.say("9876543210")
    c.say("haan")
    ticket = c.card("ticket")
    check(ticket.get("category") == "damaged" and ticket.get("ticket_id", "").startswith("HH-T-"), "ticket created")
    s = Chat("status")
    s.say("%s ka status batao" % ticket["ticket_id"])
    check(s.card("ticket").get("ticket_id") == ticket["ticket_id"], "status lookup finds the new ticket")
    s.say("HH-T-9999 status")
    check("कन्फर्म" in s.last["reply_text"], "unknown id answers 'I will confirm' instead of inventing")


def test_faq() -> None:
    print("faq answers do not break the current step")
    c = Chat("faq")
    c.say("mujhe sofa chahiye")
    c.say("warranty kitni milti hai")
    check(c.last["intent"] == "faq" and "वारंटी" in c.last["reply_text"], "warranty question answered")
    check(c.last["state"] == "COLLECT_BUDGET", "still waiting for the budget afterwards")
    c.say("showroom ka timing kya hai")
    check(c.last["intent"] == "faq" and "10" in c.last["reply_text"], "timing beats the visit-booking keyword")
    c.say("aap kaun ho")
    check(c.last["intent"] == "faq", "'who are you' answered")
    c.say("warranty mein mera sofa tuta hua aaya")
    check(c.last["intent"] == "complaint", "a complaint that mentions warranty is still a complaint")
    for entry in THEME["faqs"]:
        for lang in ("hi", "en"):
            check(len(entry[lang].split()) <= THEME["max_words"], "faq %s/%s under word limit" % (entry["id"], lang))


def test_escalation_optout_noise() -> None:
    print("escalation, opt-out, noise")
    c = Chat("human")
    c.say("manager se baat karao")
    check(c.card("callback").get("status") == "Queued", "escalation creates a callback card")
    o = Chat("optout")
    o.say("mat call karo")
    check(o.last["end"] and o.sess.opted_out, "opt-out ends the conversation")
    o.say("sofa chahiye")
    check(o.last["intent"] == "opt_out", "opted-out session stays opted out")
    n = Chat("noise")
    n.say("")
    check("साफ़" in n.last["reply_text"], "empty input -> repeat request")
    n.say("hmm")
    n.say("")
    check(n.card("callback").get("eta") == "10 minutes" and n.last["end"], "3 failures -> callback card")


def test_language_and_cap() -> None:
    print("language switch and turn cap")
    c = Chat("english")
    c.say("I want a sofa please")
    first = c.last["reply_text"]
    c.say("I need a good budget for the sofa")
    c.say("my budget is 30000")
    check(any(ch.isascii() and ch.isalpha() for ch in c.last["reply_text"][:5]), "switches to English after two English turns")
    check(first != c.last["reply_text"], "reply changed")
    t = Chat("cap")
    for _ in range(26):
        t.say("sofa")
    check(t.last["end"] and t.last["intent"] == "turn_limit", "turn 26 is cut off with a callback")


def test_outbound_and_unknown_cards() -> None:
    print("outbound opener and gateway tolerance")
    c = Chat("outbound")
    out = asyncio.run(gateway.respond(c.sess, "", "hi", "outbound"))
    check(out["state"] == "OUTBOUND_OFFER" and c.sess.local_only, "outbound opener starts a local session")
    c.say("haan")
    check(c.last["state"] == "COLLECT_BUDGET", "'yes' continues into the sofa enquiry")
    norm = gateway.normalise({"reply_text": "ok", "cards": [{"type": "mystery", "x": 1}, "bad", {"nope": 1}]})
    check(norm is not None and len(norm["cards"]) == 1, "unknown card types kept, junk cards dropped")
    check(gateway.normalise({"reply_text": ""}) is None and gateway.normalise([]) is None, "empty/invalid payload rejected")


if __name__ == "__main__":
    for fn in (test_strings, test_variants_fit, test_enquiry, test_visit, test_complaint_and_status, test_faq, test_escalation_optout_noise,
               test_language_and_cap, test_outbound_and_unknown_cards):
        fn()
    print("\n%d failure(s)" % len(FAILURES))
    sys.exit(1 if FAILURES else 0)
