# Hearth & Home — voice-first shop assistant (prototype)

A Hindi/Hinglish voice assistant for a small furniture retailer. Instead of filling an enquiry form,
a booking form or a complaint form, the customer just talks. The owner gets a small dashboard of what happened.

**Start it (no keys, no `.env` needed):**

```bash
docker compose up --build
```

Then open <http://localhost:3000>. Use Chrome or Edge for the microphone; any browser works with the typed box.

> *Hearth & Home Furnishings* and its three showrooms are fictional. All names, prices and phone numbers are made up.

## What you can do

| Say (Hindi, Hinglish or English) | What happens |
|---|---|
| "mujhe teen seater sofa chahiye" → budget | Asks budget, suggests 2 matching catalogue items |
| "kal shaam 5 baje Lake Road aana hai" | Collects day, time, showroom, repeats it back, then a booking card appears |
| "mera bed tuta hua aaya" | Creates a complaint ticket and reads its number digit by digit |
| "HH-T-0001 ka status" | Says the status in one sentence |
| "manager se baat karao" / "mat call karo" | Queues a manager callback / respects opt-out |

Extras: **Agent calls you** (the assistant opens like an outbound follow-up call to a lapsed customer),
**Owner voice summary** (speaks today's counts), and a **Test mode** with buttons for a noisy line,
a strongly accented spelling and a misheard phone number.

## Two modes

```
Browser ──POST /api/turn──▶ app (FastAPI, port 3000)
                              │ WEBHOOK_URL set?  try {WEBHOOK_URL}/demo/turn (4 s limit)
                              └─ unset / slow / error ──▶ built-in backup agent (this repo)
```

* **Offline demo mode** (default): the built-in rule-based agent in `app/fallback_agent.py` answers.
  No network, no keys. The badge says *Offline demo mode*.
* **Live agent**: set `WEBHOOK_URL` (and `DEMO_TOKEN` if your endpoint needs one), either in a `.env` file
  (see `.env.example`) or as environment variables. The badge says *Live agent* once a reply comes from it.
  If the endpoint is slow (over 4 s), down or returns an error, the app silently uses the backup agent
  for that turn and skips the endpoint for 30 seconds.

### Webhook contract

```
POST {WEBHOOK_URL}/demo/turn          header: X-Demo-Token: <token> (optional)
{ "session_id": "uuid", "text": "mera paani nahi aa raha", "lang_hint": "hi" }

→ { "reply_text": "…",                 # required, everything else optional
    "reply_audio_b64": null,           # mp3; the browser speaks reply_text if absent
    "intent": "book_visit", "state": "COLLECT_DATE", "end": false,
    "cards": [ {"type": "booking", "booking_id": "HH-V-0001", "showroom": "…", "when": "2026-12-05 17:00", "status": "Confirmed"},
               {"type": "ticket",  "ticket_id": "HH-T-0001", "category": "damaged", "status": "Open"},
               {"type": "callback", "callback_id": "HH-C-0001", "eta": "10 minutes"} ] }
```

Unknown card types and missing fields are tolerated.

## Project layout

```
app/main.py            FastAPI: page, /api/turn, /api/status, /api/reset, /api/log, /health (+ tickets, stats, summary)
app/gateway.py         webhook first, 4 s timeout, fallback, response normalising
app/fallback_agent.py  the backup agent: keyword matching in Devanagari + Latin, slot filling, dates, digit read-back
app/store.py           in-memory sessions, tickets, bookings, callbacks, call log (no database)
app/theme.json         every business-specific string, keyword, catalogue item and reply
app/static/            plain HTML/CSS/JS — no build step
tests/run_flows.py     scripted checks:  python -m tests.run_flows
```

To re-skin for another business, edit `app/theme.json` only.

## Backup agent behaviour

* Replies in simple Hindi (Devanagari) with rotating wordings and short acknowledgements so it does not repeat itself; switches to English after two full-English turns in a row.
* Matches keywords in both scripts (sofa/सोफा, almari/अलमारी, shikayat/शिकायत, …) and understands
  "kal", "parso", "shaam ko", "5 baje", "30 hazaar", spoken digits.
* Reads every number and id back digit by digit and asks for confirmation.
* Noise: empty or unusable input → "आवाज़ साफ़ नहीं आई, दोबारा बोलें।"; after 3 failures in a row it queues a callback.
* Never invents facts: unknown ids or questions get "मैं इसे कन्फर्म करके बताऊँगी।"
* At most 25 turns per session; replies are 25 words or fewer.

## Limits (honest list)

* The backup agent is rule-based. It handles the flows above, not open conversation.
* State lives in memory: a restart clears tickets, bookings and the call log. Dashboard rows marked "sample" are seed data.
* The spoken voice is the browser's own text-to-speech (the best installed Hindi voice is picked automatically), so quality depends on the device. A hosted agent can send real audio in `reply_audio_b64`.
* Voice input needs a browser with the Web Speech API (Chrome/Edge). Without it, the mic is hidden and the typed box is used.
* If the live agent fails mid-conversation, the backup agent continues without the earlier context.
* The "Agent calls you" opener is always produced by the backup agent, and that session stays in backup mode.
* The app has a small per-IP rate limit (60 requests a minute) to protect a hosted endpoint.
* No real phone calls, WhatsApp messages or databases are used anywhere.

## Run without Docker

```bash
pip install -r requirements.txt
uvicorn app.main:app --port 3000
```
