// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 AlgoSilicon Ltd
// The visitor places are shared: a page that is not watched gives its place back, and a page that finds every place
// taken waits for one. Hidden, the page pauses its stream at once (the Pause path) and draws nothing; hidden past
// HIDDEN_GRACE_S it closes the stream, which frees its place; shown again it reopens and resumes. With no interaction
// for AWAY_S it pauses, closes the stream and offers Resume. Refused (the server's busy status, which names its cap),
// it says so and retries with backoff until a place frees. Loaded after app.js (connect, send, setStatus), before draw.js.
"use strict";

const Presence = (() => {
  const q = new URLSearchParams(location.search);
  const secs = (key, dflt) => { const v = Number(q.get(key)); return v > 0 ? v : dflt; };   // overridable for audits
  const HIDDEN_GRACE_S = secs("hidden_grace_s", 60);   // hidden this long: the stream closes and its place is free
  const AWAY_S = secs("away_s", 600);                   // no pointer, key, touch or scroll this long: paused, closed
  const RETRY_S = [5, 10, 20, 30];                      // a refused newcomer's waits, the last repeated
  const RESUMED_S = 4;                                  // how long the "resumed" note stays
  let held = null;           // why the page keeps its stream closed: "hidden" | "away" | "expired" | null
  let hidePaused = false;    // the page (not the visitor) paused the stream when the tab was hidden
  let refused = null, tries = 0, hiddenTimer = 0, awayTimer = 0, retryTimer = 0, noteTimer = 0;

  const box = () => document.getElementById("presence");
  const userPaused = () => document.getElementById("play").getAttribute("aria-pressed") === "true";
  const open = () => sock && sock.readyState === WebSocket.OPEN;

  function show(text, action) {
    const b = box(), msg = document.createElement("span");
    msg.textContent = text;
    const parts = [msg];
    if (action) {
      const btn = document.createElement("button");
      btn.type = "button"; btn.textContent = action.label; btn.addEventListener("click", action.run);
      parts.push(btn);
    }
    b.replaceChildren(...parts);
    b.hidden = !text;
    b.dataset.state = held || (refused ? "busy" : text ? "note" : "");
  }

  function reopen(announce) {
    held = null; refused = null;
    clearTimeout(retryTimer);
    show("");
    connect(S.asked == null ? null : S.asked);
    if (announce) S.announce = announce;
    activity();
  }

  function release(why) {          // close the stream and keep it closed: its place goes to someone else
    held = why; refused = null;
    clearTimeout(hiddenTimer); clearTimeout(retryTimer);
    if (sock) { sock.onclose = null; sock.onmessage = null; sock.close(); sock = null; }
    if (why === "away") {
      setStatus("paused: away");
      show("Paused while you were away.", { label: "Resume", run: () => reopen("resumed") });
    } else {
      setStatus("paused: tab hidden");
      show("");
    }
  }

  function hidden() {
    if (held) return;
    if (open() && !userPaused()) { send({ cmd: "pause" }); hidePaused = true; showStream(); }
    clearTimeout(hiddenTimer);
    hiddenTimer = setTimeout(() => { if (document.hidden && !held) release("hidden"); }, HIDDEN_GRACE_S * 1000);
  }

  function visible() {
    clearTimeout(hiddenTimer);
    if (held === "hidden") reopen("resumed");
    else if (!held && hidePaused && open()) { send({ cmd: "play" }); resumed(); }
    hidePaused = false;
    if (!held) showStream();
    if (typeof redrawAll === "function") redrawAll();
  }

  function resumed() {
    show("resumed");
    clearTimeout(noteTimer);
    noteTimer = setTimeout(() => { if (box().dataset.state === "note") show(""); }, RESUMED_S * 1000);
  }

  function activity() {
    clearTimeout(awayTimer);
    if (held === "expired") return;
    if (held !== "away") awayTimer = setTimeout(() => { if (held !== "away") release("away"); }, AWAY_S * 1000);
  }

  function countdown(cap, left) {
    const n = cap != null ? `All ${cap} places are in use` : (refused.message || "Every place is in use");
    show(`${n}; retrying in ${left} s`);
    setStatus("waiting for a place");
    if (left <= 0) {
      if (document.hidden) { refused = null; held = "hidden"; show(""); return; }   // retried once shown
      return reopen(null);
    }
    retryTimer = setTimeout(() => countdown(cap, left - 1), 1000);
  }

  document.addEventListener("visibilitychange", () => (document.hidden ? hidden() : visible()));
  for (const ev of ["pointerdown", "pointermove", "keydown", "touchstart", "wheel", "scroll"])
    window.addEventListener(ev, activity, { capture: true, passive: true });
  activity();

  return {
    HIDDEN_GRACE_S, AWAY_S,
    busy(h) { refused = h; },                 // the server's refusal: the close that follows waits and retries
    idle() { release("away"); },              // the server closed a stream paused or silent too long: offer Resume
    opened() {                                // a stream is open (a refusal opens one too, to say so): the pause kept
      if (held === "expired") { held = null; show(""); activity(); }
      if (userPaused()) send({ cmd: "pause" });
      if (S.announce) { S.announce = null; resumed(); }
      if (document.hidden) hidden();
    },
    closed() {                                // true: the page itself handles this close (a refusal)
      if (!refused) { tries = 0; return false; }
      const wait = RETRY_S[Math.min(tries, RETRY_S.length - 1)];
      tries += 1;
      clearTimeout(retryTimer);
      countdown(refused.max_visitors, wait);
      return true;
    },
    expired() {
      held = "expired"; refused = null; tries = 0;
      clearTimeout(hiddenTimer); clearTimeout(awayTimer); clearTimeout(retryTimer);
      setStatus("session expired");
      show("This live session reached its time limit.", { label: "Start a new session", run: () => reopen(null) });
    },
    held: () => held,
    paused: () => (userPaused() ? "paused" : hidePaused ? "paused: tab hidden" : null),   // the status word
  };
})();
