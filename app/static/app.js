(function () {
  "use strict";

  var $ = function (id) { return document.getElementById(id); };
  var sessionId = sessionStorage.getItem("hh_session") || newSession();
  var config = { samples: [], test_cases: {} };
  var recognition = null, listening = false, busy = false, currentAudio = null;
  var SR = window.SpeechRecognition || window.webkitSpeechRecognition;

  function newSession() {
    var id = (window.crypto && crypto.randomUUID) ? crypto.randomUUID() :
      "s" + Date.now().toString(36) + Math.random().toString(36).slice(2, 10);
    sessionStorage.setItem("hh_session", id);
    return id;
  }

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = text;   // textContent only: replies are never parsed as HTML
    return node;
  }

  function slug(text) { return String(text || "").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, ""); }
  function pretty(text) { return String(text || "-").replace(/_/g, " ").replace(/^./, function (c) { return c.toUpperCase(); }); }
  function pill(status) { return el("span", "pill " + slug(status), status || "-"); }

  // ------------------------------------------------------------------ chat

  function addBubble(role, text) {
    var chat = $("chat");
    var hint = chat.querySelector(".empty-hint");
    if (hint) hint.remove();
    chat.appendChild(el("div", "bubble " + role, text));
    chat.scrollTop = chat.scrollHeight;
  }

  function addCard(card) {
    var kind = ["ticket", "booking", "callback", "product"].indexOf(card.type) >= 0 ? card.type : "other";
    var box = el("div", "rec " + kind);
    var rows = [];
    if (kind === "ticket") {
      box.appendChild(el("div", "kind", "Ticket"));
      box.appendChild(el("div", "big", card.ticket_id || "-"));
      rows = [["Category", pretty(card.category)], ["Status", card.status]];
    } else if (kind === "booking") {
      box.appendChild(el("div", "kind", "Showroom visit"));
      box.appendChild(el("div", "big", card.booking_id || "-"));
      rows = [["Name", card.name], ["Showroom", card.showroom], ["When", card.when], ["Status", card.status]];
    } else if (kind === "callback") {
      box.appendChild(el("div", "kind", "Callback"));
      box.appendChild(el("div", "big", card.callback_id || "Callback queued"));
      rows = [["Reason", card.reason], ["Call in", card.eta], ["Status", card.status]];
    } else if (kind === "product") {
      box.appendChild(el("div", "kind", "Suggestion"));
      box.appendChild(el("div", "big", card.name || "-"));
      rows = [["Price", card.price]];
    } else {
      box.appendChild(el("div", "kind", pretty(card.type)));   // unknown card type: show its fields generically
      Object.keys(card).filter(function (k) { return k !== "type"; }).slice(0, 6)
        .forEach(function (k) { rows.push([pretty(k), typeof card[k] === "object" ? JSON.stringify(card[k]) : card[k]]); });
    }
    var dl = el("dl");
    rows.forEach(function (r) {
      if (r[1] === undefined || r[1] === null || r[1] === "") return;
      dl.appendChild(el("dt", null, r[0]));
      var dd = el("dd");
      if (r[0] === "Status") dd.appendChild(pill(String(r[1]))); else dd.textContent = String(r[1]);
      dl.appendChild(dd);
    });
    box.appendChild(dl);
    $("chat").appendChild(box);
    $("chat").scrollTop = $("chat").scrollHeight;
  }

  function setBadge(mode) {
    var badge = $("modeBadge");
    var live = mode === "live";
    badge.textContent = live ? "Live agent" : "Offline demo mode";
    badge.className = "badge " + (live ? "badge-live" : "badge-off");
  }

  // ------------------------------------------------------------------ voice out

  function stopSpeaking() {
    if (window.speechSynthesis) window.speechSynthesis.cancel();
    if (currentAudio) { currentAudio.pause(); currentAudio = null; }
  }

  function speak(text, audioB64) {
    stopSpeaking();
    if (audioB64) {
      try {
        currentAudio = new Audio("data:audio/mpeg;base64," + audioB64);
        currentAudio.play().catch(function () { browserSpeak(text); });
        return;
      } catch (e) { /* fall through to browser speech */ }
    }
    browserSpeak(text);
  }

  // Prefer the most natural-sounding installed voice (neural/Google/Apple premium) for the language.
  function pickVoice(lang) {
    var base = lang.slice(0, 2).toLowerCase();
    var voices = window.speechSynthesis.getVoices().filter(function (v) { return v.lang.toLowerCase().replace("_", "-").indexOf(base) === 0; });
    function score(v) {
      var s = v.lang.replace("_", "-").toLowerCase() === lang.toLowerCase() ? 2 : 0;
      if (/google|neural|natural|online|premium|enhanced|wavenet/i.test(v.name)) s += 3;
      if (/lekha|kalpana|swara|neerja|heera|veena|rishi/i.test(v.name)) s += 2;
      if (v.localService === false) s += 1;
      return s;
    }
    return voices.sort(function (a, b) { return score(b) - score(a); })[0];
  }

  // Speak sentence by sentence so there are natural pauses instead of one flat run-on.
  function browserSpeak(text) {
    if (!window.speechSynthesis || !text) return;
    var lang = /[ऀ-ॿ]/.test(text) ? "hi-IN" : "en-IN";
    var voice = pickVoice(lang);
    (text.match(/[^।.?!]+[।.?!]?/g) || [text]).forEach(function (part) {
      part = part.trim();
      if (!part) return;
      var utter = new SpeechSynthesisUtterance(part);
      utter.lang = lang;
      if (voice) utter.voice = voice;
      utter.rate = 0.94;
      utter.pitch = 1.05;
      window.speechSynthesis.speak(utter);
    });
  }

  // ------------------------------------------------------------------ talking to the API

  function api(path, options) {
    return fetch(path, options).then(function (r) {
      return r.json().then(function (data) { if (!r.ok) throw new Error(data.error || ("HTTP " + r.status)); return data; });
    });
  }

  function send(text, opts) {
    opts = opts || {};
    if (busy) return Promise.resolve();
    busy = true;
    stopSpeaking();
    if (!opts.start) addBubble("user", text === "" ? "(no speech detected)" : text);
    var typing = el("div", "bubble agent typing", "");   // three animated dots while the agent "thinks"
    typing.appendChild(el("span")); typing.appendChild(el("span")); typing.appendChild(el("span"));
    $("chat").appendChild(typing); $("chat").scrollTop = $("chat").scrollHeight;
    var started = Date.now();
    return api("/api/turn", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_id: sessionId, text: text, lang_hint: $("langSelect").value, start: opts.start || null })
    }).then(function (res) {      // keep the dots up for at least ~0.6 s so replies feel natural, not instant
      return new Promise(function (resolve) { setTimeout(function () { resolve(res); }, Math.max(0, 600 - (Date.now() - started))); });
    }).then(function (res) {
      typing.remove();
      setBadge(res.mode);
      addBubble("agent", res.reply_text);
      (res.cards || []).forEach(addCard);
      if (res.end) addBubble("system", "Conversation ended. Tap “New conversation” to start again.");
      speak(res.reply_text, res.reply_audio_b64);
    }).catch(function (err) {
      typing.remove();
      addBubble("system", "Could not reach the assistant (" + err.message + "). You can keep typing and try again.");
    }).then(function () { busy = false; });
  }

  // ------------------------------------------------------------------ voice in

  function setupMic() {
    if (!SR) { $("micBtn").style.display = "none"; return; }      // unsupported browser: typed box only
    recognition = new SR();
    recognition.interimResults = true;
    recognition.maxAlternatives = 1;
    var finalText = "", gotSpeech = false;

    recognition.onstart = function () { listening = true; finalText = ""; gotSpeech = false; $("micBtn").classList.add("listening"); };
    recognition.onspeechstart = stopSpeaking;                       // barge-in: stop talking the moment the user speaks
    recognition.onresult = function (event) {
      var interim = "";
      for (var i = event.resultIndex; i < event.results.length; i++) {
        if (event.results[i].isFinal) finalText += event.results[i][0].transcript; else interim += event.results[i][0].transcript;
      }
      gotSpeech = true;
      showLive(finalText + interim);
    };
    recognition.onerror = function (event) { if (event.error === "no-speech") gotSpeech = false; };
    recognition.onend = function () {
      listening = false; $("micBtn").classList.remove("listening"); showLive("");
      send(gotSpeech ? finalText.trim() : "");
    };
  }

  function showLive(text) { var box = $("live"); box.hidden = !text; box.textContent = text ? "🎤 " + text : ""; }

  function toggleMic() {
    if (!recognition) return;
    stopSpeaking();
    if (listening) { recognition.stop(); return; }
    recognition.lang = $("langSelect").value === "en" ? "en-IN" : "hi-IN";
    try { recognition.start(); } catch (e) { /* already started */ }
  }

  // ------------------------------------------------------------------ tabs and dashboards

  function showTab(name) {
    document.querySelectorAll(".tab").forEach(function (t) { t.classList.toggle("active", t.dataset.tab === name); });
    document.querySelectorAll(".panel").forEach(function (p) { p.classList.toggle("active", p.id === "tab-" + name); });
    if (name === "calls") loadCalls();
    if (name === "tickets") loadTickets();
    if (name === "stats") loadStats();
  }

  var calls = [], callFilter = "All", openCall = null, ticketFilter = "All", ticketData = null;

  function statCards(target, s, full) {
    var items = [["Total sessions", s.sessions, "blue"], ["Visit bookings", s.bookings, "green"],
                 ["Tickets", s.tickets, "red"], ["Callbacks", s.callbacks, "purple"], ["Average turns", s.avg_turns, "cyan"]];
    if (full) items.push(["Opt-outs", s.opt_outs, "blue"], ["Enquiries", s.enquiries, "green"]);
    target.textContent = "";
    items.forEach(function (i) {
      var box = el("div", "stat tint-" + i[2]);
      box.appendChild(el("div", "label", i[0])); box.appendChild(el("div", "num", String(i[1])));
      target.appendChild(box);
    });
  }

  function chipRow(target, values, current, onPick) {
    target.textContent = "";
    values.forEach(function (v) {
      var chip = el("button", "chip" + (v === current ? " active" : ""), v); chip.type = "button";
      chip.addEventListener("click", function () { onPick(v); });
      target.appendChild(chip);
    });
  }

  function loadCalls() {
    Promise.all([api("/api/log"), api("/api/stats")]).then(function (r) {
      calls = r[0].calls;
      statCards($("callStats"), r[1], false);
      renderCalls();
    }).catch(function () {});
  }

  function renderCalls() {
    var statuses = ["All"].concat(calls.map(function (c) { return c.status; }).filter(function (v, i, a) { return a.indexOf(v) === i; }));
    chipRow($("callFilters"), statuses, callFilter, function (v) { callFilter = v; renderCalls(); });
    var shown = calls.filter(function (c) { return callFilter === "All" || c.status === callFilter; });
    $("callCount").textContent = "(" + shown.length + " shown)";
    var body = $("callsBody"); body.textContent = "";
    if (!shown.length) { var empty = el("tr"); var cell = el("td", "muted", "No calls yet. Talk to the assistant and they will appear here."); cell.colSpan = 6; empty.appendChild(cell); body.appendChild(empty); }
    shown.forEach(function (c) {
      var tr = el("tr", "data");
      var who = el("td"); who.appendChild(el("b", null, c.name + (c.sample ? " (sample)" : ""))); who.appendChild(el("span", "sub", "Session " + c.session_id));
      tr.appendChild(who);
      tr.appendChild(el("td", null, c.time));
      tr.appendChild(el("td", "mono", String(c.turns)));
      var intent = el("td"); intent.appendChild(el("span", "tag", c.intent)); tr.appendChild(intent);
      var status = el("td"); status.appendChild(pill(c.status)); tr.appendChild(status);
      tr.appendChild(el("td", null, c.sample ? "-" : (c.mode === "live" ? "Live" : "Backup")));
      tr.addEventListener("click", function () { openCall = openCall === c.session_id ? null : c.session_id; renderCalls(); });
      body.appendChild(tr);
      if (openCall === c.session_id) body.appendChild(callDetail(c));
    });
  }

  function callDetail(c) {
    var tr = el("tr", "detail"), td = el("td"); td.colSpan = 6;
    var strip = el("div", "strip");
    [["Final state", c.final_state], ["Turns", String(c.turns)], ["Last intent", c.intent], ["Agent", c.sample ? "-" : c.mode]].forEach(function (i) {
      var box = el("div"); box.appendChild(el("span", "micro", i[0])); box.appendChild(el("b", null, i[1])); strip.appendChild(box);
    });
    td.appendChild(strip);
    td.appendChild(el("span", "micro", "Transcript"));
    var tr2 = el("div", "tr");
    if (!c.transcript.length) tr2.appendChild(el("p", "muted small", "No transcript for sample rows."));
    c.transcript.forEach(function (m) {
      var bubble = el("div", "b " + m.role); bubble.appendChild(el("span", "who", m.role === "agent" ? "Assistant" : "Customer"));
      bubble.appendChild(document.createTextNode(m.text || "(no speech)")); tr2.appendChild(bubble);
    });
    td.appendChild(tr2); tr.appendChild(td);
    return tr;
  }

  function fillList(id, items, make) {
    var box = $(id); box.textContent = "";
    if (!items.length) { box.appendChild(el("p", "muted small", "Nothing here yet.")); return; }
    items.forEach(function (item) { var rec = make(item); box.appendChild(rec); });
  }

  function recCard(item, kindLabel, title, rows) {
    var box = el("div", "rec " + item.type);
    box.appendChild(el("div", "kind", kindLabel));
    box.appendChild(el("div", "big", title));
    var dl = el("dl");
    rows.forEach(function (r) {
      dl.appendChild(el("dt", null, r[0]));
      var dd = el("dd");
      if (r[0] === "Status") dd.appendChild(pill(r[1])); else dd.textContent = r[1] || "-";
      dl.appendChild(dd);
    });
    box.appendChild(dl);
    return box;
  }

  function loadTickets() {
    api("/api/tickets").then(function (d) {
      ticketData = d;
      var all = ["All"].concat(d.tickets.map(function (t) { return t.status; }).filter(function (v, i, a) { return a.indexOf(v) === i; }));
      chipRow($("ticketFilters"), all, ticketFilter, function (v) { ticketFilter = v; loadTickets(); });
      var tickets = d.tickets.filter(function (t) { return ticketFilter === "All" || t.status === ticketFilter; });
      fillList("ticketList", tickets, function (t) {
        return recCard(t, "Ticket", t.ticket_id, [["Category", pretty(t.category)], ["Contact", t.contact], ["Status", t.status], ["Created", t.created]]);
      });
      fillList("bookingList", d.bookings, function (b) {
        return recCard(b, "Visit", b.booking_id, [["Name", b.name], ["Showroom", b.showroom], ["When", b.when], ["Status", b.status]]);
      });
      fillList("callbackList", d.callbacks, function (c) {
        return recCard(c, "Callback", c.callback_id, [["Reason", c.reason], ["Call in", c.eta], ["Status", c.status]]);
      });
    }).catch(function () {});
  }

  function loadStats() {
    api("/api/stats").then(function (s) { statCards($("statGrid"), s, true); }).catch(function () {});
  }

  // ------------------------------------------------------------------ extras

  function runTest(name) {
    var cases = config.test_cases[name];
    var steps = Array.isArray(cases) ? cases : [cases];
    return steps.reduce(function (chain, text) { return chain.then(function () { return send(text); }); }, Promise.resolve());
  }

  function resetConversation() {
    stopSpeaking();
    api("/api/reset", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ session_id: sessionId }) })
      .catch(function () {}).then(function () {
        sessionId = newSession();
        $("chat").textContent = "";
        $("chat").appendChild(el("p", "empty-hint", "Tap the mic and speak, or type below. Try one of the sample phrases."));
      });
  }

  function init() {
    $("chat").appendChild(el("p", "empty-hint", "Tap the mic and speak, or type below. Try one of the sample phrases."));
    setupMic();
    $("micBtn").addEventListener("click", toggleMic);
    $("typeForm").addEventListener("submit", function (e) {
      e.preventDefault();
      var text = $("typeInput").value.trim();
      if (!text) return;
      $("typeInput").value = "";
      send(text);
    });
    document.querySelectorAll(".tab").forEach(function (t) { t.addEventListener("click", function () { showTab(t.dataset.tab); }); });
    $("testToggle").addEventListener("change", function (e) { $("testPanel").hidden = !e.target.checked; });
    document.querySelectorAll("[data-test]").forEach(function (b) { b.addEventListener("click", function () { runTest(b.dataset.test); }); });
    $("outboundBtn").addEventListener("click", function () { resetConversationThen(function () { send("", { start: "outbound" }); }); });
    $("summaryBtn").addEventListener("click", function () {
      api("/api/summary?lang=" + $("langSelect").value).then(function (d) { addBubble("agent", d.text); speak(d.text); });
    });
    $("resetBtn").addEventListener("click", resetConversation);
    if (window.speechSynthesis) window.speechSynthesis.onvoiceschanged = function () {};

    api("/api/config").then(function (c) {
      config = c;
      $("bizName").textContent = c.business.name;
      c.samples.forEach(function (s) {
        var chip = el("button", "chip", s.label); chip.type = "button";
        chip.title = s.text;
        chip.addEventListener("click", function () { send(s.text); });
        $("samples").appendChild(chip);
      });
    }).catch(function () {});
    api("/api/status").then(function (s) { setBadge(s.mode); }).catch(function () { setBadge("offline"); });
  }

  function resetConversationThen(fn) {
    api("/api/reset", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ session_id: sessionId }) })
      .catch(function () {}).then(function () { sessionId = newSession(); $("chat").textContent = ""; fn(); });
  }

  init();
})();
