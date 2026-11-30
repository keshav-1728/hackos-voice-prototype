"""Built-in backup agent: a small rule-based Hindi/Hinglish assistant.

It needs no keys and no network. It reads every keyword, catalogue item and reply
string from theme.json, so swapping the theme means editing that one file.

Flow per turn:  parse() -> route() -> one of the flow functions -> a reply dict.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from . import store
from .store import Session, THEME

MAX_TURNS = THEME["max_turns"]
MAX_WORDS = THEME["max_words"]
OPEN_H, CLOSE_H = THEME["hours"]["open"], THEME["hours"]["close"]

# ---------------------------------------------------------------- text helpers

_PUNCT = re.compile(r"[!\"#$%&'()*+,\-/;<=>?@\[\]\\^_`{|}~।॥–—‘’“”]")
_DEV_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")
_ID_RE = re.compile(r"\bhh[\s\-_]*([tvc])[\s\-_]*(\d{4})\b", re.I)


def normalize(text: str) -> str:
    """Lowercase, drop nukta, unify chandrabindu, Devanagari digits -> ASCII, strip punctuation."""
    t = unicodedata.normalize("NFD", (text or "").lower()).replace("़", "")
    t = unicodedata.normalize("NFC", t).replace("ँ", "ं").translate(_DEV_DIGITS)
    t = _PUNCT.sub(" ", t)
    t = re.sub(r"(?<!\d)\.|\.(?!\d)", " ", t)   # keep dots only inside numbers
    t = re.sub(r"(?<!\d):|:(?!\d)", " ", t)     # keep colons only inside times
    return re.sub(r"\s+", " ", t).strip()


def _kws(items: List[str]) -> List[str]:
    return [normalize(k) for k in items]


KW = {name: _kws(words) for name, words in THEME["intents"].items()}
PRODUCT_KW = {key: _kws(cat["keywords"]) for key, cat in THEME["categories"].items()}
COMPLAINT_KW = {key: _kws(cat["keywords"]) for key, cat in THEME["complaint_categories"].items()}
SHOWROOM_KW = {s["id"]: _kws(s["keywords"]) for s in THEME["showrooms"]}
SHOWROOMS = {s["id"]: s for s in THEME["showrooms"]}
DAYPART_KW = {key: _kws(v["keywords"]) for key, v in THEME["dayparts"].items()}
WEEKDAY_KW = [_kws(names) for names in THEME["days"]["weekdays"]]
MONTHS = {normalize(n): i + 1 for i, m in enumerate(THEME["months"]) for n in m["names"]}

DIGIT_WORDS = {w: i for i, words in enumerate([
    ["zero", "shunya", "sunya", "शून्य"], ["ek", "one", "एक"], ["do", "two", "दो"], ["teen", "three", "तीन"],
    ["char", "chaar", "four", "चार"], ["paanch", "panch", "five", "पांच"], ["chhe", "chhah", "che", "six", "छह"],
    ["saat", "seven", "सात"], ["aath", "eight", "आठ"], ["nau", "nine", "नौ"]]) for w in words}
WORD_NUM = dict(DIGIT_WORDS, **{"das": 10, "ten": 10, "pandrah": 15, "bees": 20, "pachees": 25, "tees": 30,
                                 "chalis": 40, "pachas": 50, "saath": 60, "sattar": 70, "assi": 80,
                                 "nabbe": 90, "सौ": 100, "दस": 10, "बीस": 20, "तीस": 30, "चालीस": 40,
                                 "पचास": 50, "साठ": 60, "सत्तर": 70, "अस्सी": 80})
MULT = {"lakh": 100000, "lakhs": 100000, "lac": 100000, "लाख": 100000, "hazaar": 1000, "hazar": 1000,
        "hajar": 1000, "hajaar": 1000, "thousand": 1000, "हजार": 1000, "k": 1000}
SPOKEN_DIGITS = {"hi": ["शून्य", "एक", "दो", "तीन", "चार", "पाँच", "छह", "सात", "आठ", "नौ"],
                 "en": ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine"]}
SPOKEN_LETTERS = {"hi": {"H": "एच", "T": "टी", "V": "वी", "C": "सी"}, "en": {}}

HINGLISH_MARKERS = set(_kws(["mujhe", "chahiye", "hai", "hain", "ka", "ki", "ke", "ko", "mera", "meri", "mere",
                             "kal", "aaj", "parso", "nahi", "haan", "kya", "kab", "aana", "karo", "kijiye",
                             "tuta", "aaya", "baje", "shaam", "subah", "mein", "aap", "se", "batao", "dikhao"]))
ENGLISH_MARKERS = set(_kws(["i", "want", "need", "the", "my", "is", "please", "would", "like", "looking", "can",
                            "you", "what", "tomorrow", "evening", "morning", "for", "of", "at", "on", "in", "with",
                            "arrived", "damaged", "ticket", "status", "book", "visit", "price", "buy"]))


def has(norm: str, words: List[str]) -> bool:
    """Keyword match: long or multi-word keywords match as token prefixes, short ones as whole tokens."""
    padded = " %s " % norm
    for word in words:
        if " " in word or len(word) >= 5:
            if " %s" % word in padded:
                return True
        elif " %s " % word in padded:
            return True
    return False


FAQS = [(f["id"], _kws(f["keywords"]), f) for f in THEME["faqs"]]
_NAME_RE = re.compile(r"^[a-zऀ-ॿ]+$")
NAME_STOP = set(_kws(["hai", "hain", "hu", "hoon", "hun", "है", "हूं", "ji", "जी", "is", "the", "my", "name", "mera",
                      "naam", "main", "mai", "i", "am", "मेरा", "नाम", "मैं", "aap", "sir", "madam", "bolo", "bol"]))
NAME_BLOCK = {w for words in list(KW.values()) + list(PRODUCT_KW.values()) + list(SHOWROOM_KW.values())
              for w in words if " " not in w}


def extract_name(norm: str) -> Optional[str]:
    """Pick a 1-3 word first/last name out of 'mera naam Rohit hai' or just 'Rohit Sharma'."""
    words = [t for t in norm.split() if _NAME_RE.match(t) and t not in NAME_STOP and t not in NAME_BLOCK]
    return " ".join(w.capitalize() for w in words[:3]) if words else None


# ---------------------------------------------------------------- entity parsing

def _num(token: str) -> Optional[float]:
    if re.fullmatch(r"\d+(\.\d+)?", token):
        return float(token)
    return float(WORD_NUM[token]) if token in WORD_NUM else None


def extract_budget(tokens: List[str], bare_ok: bool) -> Optional[int]:
    for i, tok in enumerate(tokens):
        if tok in MULT and i > 0 and _num(tokens[i - 1]) is not None:
            return int(_num(tokens[i - 1]) * MULT[tok])
        m = re.fullmatch(r"(\d+(?:\.\d+)?)k", tok)
        if m:
            return int(float(m.group(1)) * 1000)
    for tok in tokens:
        if tok.isdigit() and 4 <= len(tok) <= 7:
            return int(tok)
    if bare_ok:
        for tok in tokens:
            if tok.isdigit() and 1 <= len(tok) <= 3:
                return int(tok) * 1000
    return None


def extract_digits(tokens: List[str]) -> str:
    """Collect digits from numeric tokens and runs of spoken digit words (3+ words in a row)."""
    out: List[str] = []
    run: List[str] = []
    numeric = False

    def flush() -> None:
        nonlocal run, numeric
        if run and (numeric or len(run) >= 3):
            out.extend(run)
        run, numeric = [], False

    for tok in tokens:
        if tok.isdigit():
            run.extend(tok)
            numeric = True
        elif tok in DIGIT_WORDS:
            run.append(str(DIGIT_WORDS[tok]))
        else:
            flush()
    flush()
    return "".join(out)


def parse_day(norm: str, today: date) -> Tuple[Optional[date], str]:
    """Return (date, matched_text). matched_text is blanked later so '5 december' is not read as a time."""
    for key, offset in (("day_after", 2), ("tomorrow", 1), ("today", 0)):
        if has(norm, _kws(THEME["days"][key])):
            return today + timedelta(days=offset), ""
    for index, names in enumerate(WEEKDAY_KW):
        if has(norm, names):
            return today + timedelta(days=(index - today.weekday()) % 7 or 7), ""
    for m in re.finditer(r"(?<![\d:.])(\d{1,2})(?:st|nd|rd|th)?\s+(\S+)", norm):
        month = MONTHS.get(m.group(2))
        if month:
            try:
                picked = date(today.year, month, int(m.group(1)))
            except ValueError:
                continue
            return (picked if picked >= today else picked.replace(year=today.year + 1)), m.group(0)
    return None, ""


def parse_time(norm: str, expecting: bool) -> Optional[str]:
    """Return 'HH:MM', 'bad' (outside showroom hours / invalid) or None when no time is present."""
    part = next((k for k, words in DAYPART_KW.items() if has(norm, words)), None)
    hour = minute = None
    marker = None
    m = re.search(r"(?<![\d.])(\d{1,2}):(\d{2})(?!\d)", norm)
    if m:
        hour, minute = int(m.group(1)), int(m.group(2))
    else:
        m = re.search(r"(?<![\d:.])(\d{1,2})\s*(baje|bje|bajey|बजे|am|pm)(?=\s|$)", norm)
        if m:
            hour, minute, marker = int(m.group(1)), 0, m.group(2)
        elif expecting:
            m = re.search(r"(?<![\d:.])(\d{1,2})(?![\d:.])", norm)
            if m:
                hour, minute = int(m.group(1)), 0
    if hour is None:
        return THEME["dayparts"][part]["default"] if part else None
    if hour > 23 or minute > 59:
        return "bad"
    if marker == "pm" or (marker != "am" and part in ("afternoon", "evening")):
        hour = hour + 12 if hour < 12 else hour
    elif marker == "am" or part == "morning":
        pass
    elif 1 <= hour <= 8:  # no hint: showroom hours are 10-20, so small numbers mean afternoon/evening
        hour += 12
    if not OPEN_H <= hour < CLOSE_H:
        return "bad"
    return "%02d:%02d" % (hour, minute)


@dataclass
class Parsed:
    raw: str
    norm: str
    tokens: List[str]
    ids: List[Tuple[str, str]] = field(default_factory=list)
    digits: str = ""
    product: Optional[str] = None
    budget: Optional[int] = None
    flex: bool = False
    day: Optional[date] = None
    time: Optional[str] = None
    showroom: Optional[str] = None
    category: Optional[str] = None
    faq: Optional[str] = None
    name: Optional[str] = None
    intents: set = field(default_factory=set)
    yes: bool = False
    no: bool = False

    @property
    def has_entity(self) -> bool:
        return bool(self.product or self.budget or self.flex or self.day or self.time or self.showroom
                    or self.category or self.digits or self.ids or self.name)


def parse(raw: str, sess: Session) -> Parsed:
    pre = (raw or "").lower().translate(_DEV_DIGITS)
    ids = [(m.group(1).upper(), m.group(2)) for m in _ID_RE.finditer(pre)]
    norm = normalize(_ID_RE.sub(" ", pre))
    p = Parsed(raw=raw or "", norm=norm, tokens=norm.split(), ids=ids)
    p.digits = extract_digits(p.tokens)
    for name in ("greeting", "thanks", "enquiry", "book_visit", "complaint", "status", "cancel", "human", "opt_out"):
        if has(norm, KW[name]):
            p.intents.add(name)
    if sess.state != "COLLECT_NAME":  # while we are asking for a name, "aapka naam" etc. is not a question
        p.faq = next((fid for fid, words, _ in FAQS if has(norm, words)), None)
        if p.faq:
            p.intents.add("faq")
    else:
        p.name = extract_name(norm)
    if ids:
        p.intents.add("status")
    p.yes, p.no = has(norm, KW["yes"]), has(norm, KW["no"])
    p.product = next((k for k, words in PRODUCT_KW.items() if has(norm, words)), None)
    p.category = next((k for k, words in COMPLAINT_KW.items() if has(norm, words)), None)
    if p.category:
        p.intents.add("complaint")
    p.showroom = next((k for k, words in SHOWROOM_KW.items() if has(norm, words)), None)
    p.flex = has(norm, KW["flex_budget"])
    p.budget = extract_budget(p.tokens, sess.state == "COLLECT_BUDGET")
    p.day, matched = parse_day(norm, store.now_ist().date())
    time_text = norm.replace(matched, " ") if matched else norm
    for words in SHOWROOM_KW.values():  # "sector 12" must not be read as 12 o'clock
        for word in words:
            time_text = time_text.replace(word, " ")
    p.time = parse_time(time_text, sess.state == "COLLECT_TIME")
    return p


# ---------------------------------------------------------------- reply helpers

def say(sess: Session, key: str, **fmt: Any) -> str:
    """Pick a reply wording (rotating through variants so it does not repeat word for word) and fill it in."""
    pool = [THEME["strings"][key][sess.lang]] + THEME.get("variants", {}).get(key, {}).get(sess.lang, [])
    text = pool[sess.turns % len(pool)].format(**fmt)
    acks = THEME["acks"]
    if key in acks["keys"] and sess.turns > 1 and sess.fails == 0:
        text = "%s %s" % (acks[sess.lang][sess.turns % len(acks[sess.lang])], text)  # a human-sounding acknowledgement
    return _limit(text)


def _limit(text: str) -> str:
    """Hard guard for the 25-word rule: cut at the last sentence end inside the limit."""
    words = text.split()
    if len(words) <= MAX_WORDS:
        return text
    cut = " ".join(words[:MAX_WORDS])
    end = max(cut.rfind("।"), cut.rfind("."), cut.rfind("?"))
    return cut[:end + 1] if end > 0 else cut


def spoken_id(sess: Session, identifier: str) -> str:
    """Read an id like HH-T-0003 letter by letter and digit by digit."""
    prefix, _, number = identifier.rpartition("-")
    letters = [SPOKEN_LETTERS[sess.lang].get(c, c) for c in prefix if c.isalpha()]
    digits = [SPOKEN_DIGITS[sess.lang][int(c)] for c in number if c.isdigit()]
    return " ".join(letters) + ", " + " ".join(digits)


def spoken_digits(sess: Session, digits: str) -> str:
    return " ".join(SPOKEN_DIGITS[sess.lang][int(c)] for c in digits)


def day_label(sess: Session, day: date) -> str:
    today = store.now_ist().date()
    if day == today:
        return "आज" if sess.lang == "hi" else "today"
    if day == today + timedelta(days=1):
        return "कल" if sess.lang == "hi" else "tomorrow"
    month = THEME["months"][day.month - 1][sess.lang]
    return "%d %s" % (day.day, month)


def time_label(sess: Session, hhmm: str) -> str:
    hour, minute = int(hhmm[:2]), int(hhmm[3:])
    h12 = hour - 12 if hour > 12 else hour
    clock = "%d:%02d" % (h12, minute) if minute else str(h12)
    if sess.lang == "en":
        return "%s %s" % (clock, "PM" if hour >= 12 else "AM")
    word = "सुबह" if hour < 12 else "दोपहर" if hour < 16 else "शाम" if hour < 19 else "रात"
    return "%s %s बजे" % (word, clock)


def _name(sess: Session, item: Dict[str, Any]) -> str:
    return item["name_hi"] if sess.lang == "hi" else item["name_en"]


def _out(sess: Session, text: str, intent: str, state: Optional[str] = None,
         cards: Optional[List[Dict[str, Any]]] = None, end: bool = False, ok: bool = True) -> Dict[str, Any]:
    if state:
        sess.state = state
    if ok:
        sess.fails = 0
    if end:
        sess.ended = True
    return {"reply_text": text, "reply_audio_b64": None, "intent": intent, "state": sess.state,
            "cards": cards or [], "end": end}


def _fail(sess: Session, key: str = "unclear", intent: str = "unclear") -> Dict[str, Any]:
    """Count a consecutive failure; after 3 in a row queue a callback instead of looping forever."""
    sess.fails += 1
    if sess.fails >= 3:
        card = store.add_callback(sess, "unclear speech after 3 attempts")
        sess.fails = 0
        return _out(sess, say(sess, "callback_fail"), "callback", "CALLBACK", [card], end=True, ok=False)
    return _out(sess, say(sess, key), "noise" if key == "noise" else intent, ok=False)


# ---------------------------------------------------------------- flows

def flow_enquiry(sess: Session, p: Parsed) -> Dict[str, Any]:
    sess.intent = "enquiry"
    if p.product:
        sess.slots["product"] = p.product
    if p.budget:
        sess.slots["budget"] = p.budget
    if p.flex:
        sess.slots["budget"] = "flex"
    product = sess.slots.get("product")
    if not product:
        return _out(sess, say(sess, "ask_product"), "enquiry", "COLLECT_PRODUCT")
    cat = THEME["categories"][product]
    label = cat.get("label_obl_hi", cat["label_hi"]) if sess.lang == "hi" else cat["label_en"]  # "सोफे के लिए", not "सोफा के लिए"
    if "budget" not in sess.slots:
        return _out(sess, say(sess, "ask_budget", product=label), "enquiry", "COLLECT_BUDGET")
    items = sorted((i for i in THEME["catalogue"] if i["category"] == product), key=lambda i: i["price"])
    budget = sess.slots["budget"]
    key = "suggest"
    if budget == "flex":
        picks = [items[0], items[-1]]
    else:
        under = [i for i in items if i["price"] <= budget]
        if len(under) >= 2:
            picks = under[-2:]
        elif len(under) == 1:
            picks = [under[0], items[1]] if len(items) > 1 else under
        else:
            picks, key = items[:2], "suggest_near"
    if len(picks) < 2:
        picks = picks * 2
    cards = [{"type": "product", "name": i["name_en"], "price": "Rs {:,}".format(i["price"]),
              "category": product} for i in picks]
    text = say(sess, key, a=_name(sess, picks[0]), pa="{:,}".format(picks[0]["price"]),
               b=_name(sess, picks[1]), pb="{:,}".format(picks[1]["price"]))
    return _out(sess, text, "enquiry", "OFFER_VISIT", cards)


def flow_visit(sess: Session, p: Parsed) -> Dict[str, Any]:
    sess.intent = "book_visit"
    if p.day:
        sess.slots["day"] = p.day
    if p.showroom:
        sess.slots["showroom"] = p.showroom
    if p.time == "bad":
        sess.slots.pop("time", None)
        return _out(sess, say(sess, "time_out_of_hours"), "book_visit", "COLLECT_TIME")
    if p.time:
        sess.slots["time"] = p.time
    slots = sess.slots
    if "day" not in slots:
        return _out(sess, say(sess, "ask_day"), "book_visit", "COLLECT_DAY")
    if "time" not in slots:
        return _out(sess, say(sess, "ask_time", day=day_label(sess, slots["day"])), "book_visit", "COLLECT_TIME")
    if "showroom" not in slots:
        return _out(sess, say(sess, "ask_showroom"), "book_visit", "COLLECT_SHOWROOM")
    if p.name:
        slots["name"] = p.name
    if "name" not in slots:
        if sess.state == "COLLECT_NAME":
            return _fail(sess, "ask_name", "book_visit")
        return _out(sess, say(sess, "ask_name"), "book_visit", "COLLECT_NAME")
    room = SHOWROOMS[slots["showroom"]]
    text = say(sess, "confirm_booking", showroom=room["name_hi"] if sess.lang == "hi" else room["name"],
               day=day_label(sess, slots["day"]), time=time_label(sess, slots["time"]))
    return _out(sess, text, "book_visit", "CONFIRM_BOOKING")


def _confirm_booking(sess: Session) -> Dict[str, Any]:
    slots = sess.slots
    room = SHOWROOMS[slots["showroom"]]["name"]
    name = slots.get("name")
    card = store.add_booking(sess, room, "%s %s" % (slots["day"].isoformat(), slots["time"]), name=name)
    for key in ("day", "time", "showroom"):   # the name is kept: the same caller may book again
        slots.pop(key, None)
    sid = spoken_id(sess, card["booking_id"])
    text = say(sess, "booking_done_named", name=name, sid=sid) if name else say(sess, "booking_done", sid=sid)
    return _out(sess, text, "book_visit", "DONE", [card])


def flow_cancel(sess: Session, p: Parsed) -> Dict[str, Any]:
    """Cancel the booking named by id, or else the most recent booking of this session."""
    sess.intent = "cancel"
    booking = None
    if p.ids and p.ids[0][0] == "V":
        booking = store.find_booking("%s-%s" % (THEME["prefixes"]["booking"], p.ids[0][1]))
    elif sess.booking_ids:
        booking = store.find_booking(sess.booking_ids[-1])
    if not booking:
        return _out(sess, say(sess, "cancel_none"), "cancel", "IDLE")
    booking["status"] = "Cancelled"
    return _out(sess, say(sess, "cancel_done", sid=spoken_id(sess, booking["booking_id"])), "cancel", "IDLE",
                [store.public(booking)])


def flow_faq(sess: Session, p: Parsed) -> Dict[str, Any]:
    """Answer a policy question from theme.json without losing the step the caller was on."""
    entry = next(f for fid, _, f in FAQS if fid == p.faq)
    return _out(sess, _limit(entry[sess.lang]), "faq", None)


def flow_complaint(sess: Session, p: Parsed) -> Dict[str, Any]:
    sess.intent = "complaint"
    if p.category:
        sess.slots["category"] = p.category
    if "category" not in sess.slots:
        return _out(sess, say(sess, "ask_category"), "complaint", "COLLECT_CATEGORY")
    if "contact" not in sess.slots:
        digits = p.digits
        if sess.state != "COLLECT_CONTACT" and not digits:
            return _out(sess, say(sess, "ask_contact"), "complaint", "COLLECT_CONTACT")
        if not digits:
            return _fail(sess, "ask_contact", "complaint")
        if len(digits) == 12 and digits.startswith("91"):
            digits = digits[2:]
        if len(digits) != 10 and not ("order" in p.norm and 3 <= len(digits) <= 8):
            sess.state = "COLLECT_CONTACT"
            return _fail(sess, "contact_incomplete", "complaint")
        sess.slots["pending_contact"] = digits
        text = say(sess, "confirm_contact", digits=spoken_digits(sess, digits))
        return _out(sess, text, "complaint", "CONFIRM_CONTACT")
    return _create_ticket(sess)


def _create_ticket(sess: Session) -> Dict[str, Any]:
    category = sess.slots.pop("category")
    contact = sess.slots.pop("contact")
    card = store.add_ticket(sess, category, contact)
    label = THEME["complaint_categories"][category]["label_" + sess.lang]
    sess.slots["last_ticket"] = card["ticket_id"]
    text = say(sess, "ticket_done", category=label, sid=spoken_id(sess, card["ticket_id"]))
    return _out(sess, text, "complaint", "CONFIRM_TICKET", [card])


def flow_status(sess: Session, p: Parsed) -> Dict[str, Any]:
    sess.intent = "status"
    status_text = lambda s: THEME["status_text"].get(s, {"hi": s, "en": s})[sess.lang]  # noqa: E731
    digits = p.digits
    if p.ids:
        kind, number = p.ids[0]
        prefix = {"T": "ticket", "V": "booking", "C": "callback"}[kind]
        identifier = "%s-%s" % (THEME["prefixes"][prefix], number)
        if kind == "V":
            booking = store.find_booking(identifier)
            if booking:
                day, hhmm = booking["when"].split(" ")
                when = "%s %s" % (day_label(sess, date.fromisoformat(day)), time_label(sess, hhmm))
                text = say(sess, "status_booking", sid=spoken_id(sess, identifier), showroom=booking["showroom"],
                           when=when, status=status_text(booking["status"]))
                return _out(sess, text, "status", "IDLE", [store.public(booking)])
        else:
            ticket = store.find_ticket(identifier) if kind == "T" else None
            if ticket:
                text = say(sess, "status_ticket", sid=spoken_id(sess, identifier), status=status_text(ticket["status"]))
                return _out(sess, text, "status", "IDLE", [store.public(ticket)])
        return _out(sess, say(sess, "status_unknown"), "status", "IDLE")
    if len(digits) == 4:
        ticket = store.find_ticket("%s-%s" % (THEME["prefixes"]["ticket"], digits))
        if ticket:
            text = say(sess, "status_ticket", sid=spoken_id(sess, ticket["ticket_id"]), status=status_text(ticket["status"]))
            return _out(sess, text, "status", "IDLE", [store.public(ticket)])
        return _out(sess, say(sess, "status_unknown"), "status", "IDLE")
    if len(digits) >= 10:
        found = store.find_tickets_by_contact(digits)
        if found:
            ticket = found[-1]
            text = say(sess, "status_ticket", sid=spoken_id(sess, ticket["ticket_id"]), status=status_text(ticket["status"]))
            return _out(sess, text, "status", "IDLE", [store.public(ticket)])
        return _out(sess, say(sess, "status_unknown"), "status", "IDLE")
    if sess.state == "COLLECT_STATUS_ID":
        return _fail(sess, "ask_status_id", "status")
    return _out(sess, say(sess, "ask_status_id"), "status", "COLLECT_STATUS_ID")


# ---------------------------------------------------------------- routing

CONFIRM_STATES = ("CONFIRM_BOOKING", "CONFIRM_CONTACT", "CONFIRM_TICKET", "OFFER_VISIT", "OUTBOUND_OFFER")


def _update_language(sess: Session, p: Parsed) -> None:
    """Reply in Hindi by default; switch to English after two full-English turns in a row."""
    tokens = set(p.tokens)
    devanagari = bool(re.search(r"[ऀ-ॿ]", p.raw))
    if devanagari or tokens & HINGLISH_MARKERS:
        sess.en_streak, sess.lang = 0, "hi"
    elif len(tokens & ENGLISH_MARKERS) >= 2:
        sess.en_streak += 1
        if sess.en_streak >= 2:
            sess.lang = "en"


def _handle_confirmation(sess: Session, p: Parsed) -> Optional[Dict[str, Any]]:
    state = sess.state
    if p.no and state == "CONFIRM_BOOKING" and (p.day or p.time or p.showroom):
        return flow_visit(sess, p)  # "no, make it 6 pm" -> update the slot and confirm again
    if p.no and not p.yes:
        if state == "CONFIRM_BOOKING":
            for key in ("day", "time"):
                sess.slots.pop(key, None)
            return _out(sess, say(sess, "reask_day"), "book_visit", "COLLECT_DAY")
        if state == "CONFIRM_CONTACT":
            sess.slots.pop("pending_contact", None)
            return _out(sess, say(sess, "contact_wrong"), "complaint", "COLLECT_CONTACT")
        if state == "CONFIRM_TICKET":
            text = say(sess, "ticket_reread", sid=spoken_id(sess, sess.slots.get("last_ticket", "HH-T-0000")))
            return _out(sess, text, "complaint", "CONFIRM_TICKET")
        return _out(sess, say(sess, "declined"), "declined", "IDLE", end=state == "OUTBOUND_OFFER")
    if p.yes and not p.no:
        if state == "CONFIRM_BOOKING":
            return _confirm_booking(sess)
        if state == "CONFIRM_CONTACT":
            sess.slots["contact"] = sess.slots.pop("pending_contact")
            return _create_ticket(sess)
        if state == "CONFIRM_TICKET":
            return _out(sess, say(sess, "ticket_ack"), "complaint", "DONE")
        if state == "OFFER_VISIT":
            return flow_visit(sess, p)
        if state == "OUTBOUND_OFFER":
            return flow_enquiry(sess, p)
    return None


def route(sess: Session, p: Parsed) -> Dict[str, Any]:
    if sess.opted_out:
        return _out(sess, say(sess, "opt_out"), "opt_out", "DONE", end=True)
    if sess.turns > MAX_TURNS:
        cards = [] if sess.callback_ids else [store.add_callback(sess, "conversation exceeded %d turns" % MAX_TURNS)]
        return _out(sess, say(sess, "turn_limit"), "turn_limit", "DONE", cards, end=True)
    if sess.state in CONFIRM_STATES and (p.yes or p.no) and not p.intents - {"yes", "no"}:
        reply = _handle_confirmation(sess, p)
        if reply:
            return reply
    # noise: nothing heard, or a single word we cannot use
    understood = bool(p.intents or p.has_entity)
    if not p.tokens or (len(p.tokens) < 2 and not understood):
        return _fail(sess, "noise")
    if "opt_out" in p.intents:
        sess.opted_out = True
        return _out(sess, say(sess, "opt_out"), "opt_out", "DONE", end=True)
    if "human" in p.intents:
        sess.escalated = True
        card = store.add_callback(sess, "customer asked for a manager")
        return _out(sess, say(sess, "human"), "escalate", "ESCALATED", [card])
    state_intent = {"COLLECT_PRODUCT": "enquiry", "COLLECT_BUDGET": "enquiry", "COLLECT_DAY": "book_visit",
                    "COLLECT_TIME": "book_visit", "COLLECT_SHOWROOM": "book_visit", "COLLECT_NAME": "book_visit",
                    "COLLECT_CATEGORY": "complaint", "COLLECT_CONTACT": "complaint", "COLLECT_STATUS_ID": "status"}
    explicit = [name for name in ("status", "cancel", "complaint", "faq", "book_visit", "enquiry") if name in p.intents]
    if explicit:
        chosen = explicit[0]
    elif sess.state in state_intent and p.has_entity:
        chosen = state_intent[sess.state]       # the caller is simply answering our last question
    elif p.product or p.budget:
        chosen = "enquiry"
    elif p.day or p.time or p.showroom:
        chosen = "book_visit"
    elif "greeting" in p.intents:
        return _out(sess, say(sess, "greeting"), "greeting", "IDLE")
    elif "thanks" in p.intents:
        return _out(sess, say(sess, "goodbye"), "goodbye", "DONE", end=True)
    else:
        return _fail(sess, "unclear")
    flows = {"status": flow_status, "cancel": flow_cancel, "complaint": flow_complaint, "faq": flow_faq,
             "book_visit": flow_visit, "enquiry": flow_enquiry}
    return flows[chosen](sess, p)


def handle(sess: Session, text: str) -> Dict[str, Any]:
    """Entry point used by the gateway. Turn counting and transcripts are done by the caller."""
    p = parse(text, sess)
    _update_language(sess, p)
    return route(sess, p)


def start_outbound(sess: Session) -> Dict[str, Any]:
    """Open the conversation like a follow-up call to a lapsed customer."""
    sess.local_only = True  # the whole session stays in the backup agent so context is not lost
    sess.slots["product"] = "sofa"
    sess.intent = "outbound_followup"
    return _out(sess, say(sess, "outbound_open"), "outbound_followup", "OUTBOUND_OFFER")
