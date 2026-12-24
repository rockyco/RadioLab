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
  const LOST_S = [2, 5, 10, 20, 30];                    // a lost connection's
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
    // On a page scrolled down to the graph or further it floats over the top edge and takes no room, so what is read never
    // moves; where the header is on the screen it has its own line. One that got its line there and goes further down
    // takes the page with it.
    const graph = document.querySelector("section.graph"), top = () => graph.getBoundingClientRect().top;
    if (b.hidden) b.classList.toggle("over", top() <= 0);
    const at = window.scrollY > 0 ? top() : null, down = top() + window.scrollY;
    b.replaceChildren(...parts);
    b.hidden = !text;
    const by = at == null ? 0 : top() - at;            // none where the browser has already held its place
    if (place != null) place += top() + window.scrollY - down;      // the heading a new stream keeps in place moved with it (app.js)
    if (by) window.scrollBy({ top: by, behavior: "instant" });
    b.dataset.state = held || (refused ? "busy" : text ? "note" : "");
  }

  // Scrolled up until the header shows, a floating notice gets its own line there too: it never covers the title or menus.
  window.addEventListener("scroll", () => {
    const b = box(), graph = document.querySelector("section.graph"), top = graph.getBoundingClientRect().top;
    if (b.hidden || top <= 0 || !b.classList.contains("over")) return;
    b.classList.remove("over");
    if (place != null) place += graph.getBoundingClientRect().top - top;
  }, { passive: true });

  function reopen(announce) {
    const lost = refused && refused.lost ? refused.message : null;
    held = null; refused = null;
    clearTimeout(retryTimer);
    show("");
    connect(S.asked == null ? null : S.asked, true);
    if (lost) { show(`${lost}; trying again now`); box().dataset.state = "busy"; }      // until a stream runs
    if (announce) S.announce = announce;
    activity();
  }

  function release(why) {          // close the stream and keep it closed: its place goes to someone else
    held = why; refused = null;
    clearTimeout(hiddenTimer); clearTimeout(retryTimer);
    adrift(); S.closed = true;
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
    const n = refused.own ? refused.message : cap === 1 ? "The one place is in use" : cap != null ? `All ${cap} places are in use` : (refused.message || "Every place is in use");
    show(`${n}; retrying in ${left} s`);
    setStatus(refused.lost ? "not connected" : "waiting for a place");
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
    closed(lost) {                            // true: the page itself handles this close (a refusal, or ``lost``: what to say)
      if (!refused && lost) refused = { message: lost, lost: true };
      if (!refused) { tries = 0; return false; }
      document.body.classList.toggle("adrift", !!refused.lost);          // what is shown is from before
      const wait = refused.lost ? LOST_S[Math.min(tries, LOST_S.length - 1)] : refused.max_visitors == null ? 2 : RETRY_S[Math.min(tries, RETRY_S.length - 1)];   // its own last page: soon
      tries += 1;
      clearTimeout(retryTimer);
      countdown(refused.max_visitors, wait);
      return true;
    },
    replaced() {                              // the same visitor opened newer streams, and this one gave its place
      release("away");
      setStatus("paused: open in another tab");
      show("This demo was opened again in another tab.", { label: "Resume here", run: () => reopen("resumed") });
    },
    expired() {
      S.unsent.clear();
      held = "expired"; refused = null; tries = 0;
      clearTimeout(hiddenTimer); clearTimeout(awayTimer); clearTimeout(retryTimer);
      setStatus("session expired");
      show("This live session reached its time limit.", { label: "Start a new session", run: () => reopen(null) });
    },
    held: () => held,
    running() { tries = 0; document.body.classList.remove("adrift"); if (box().dataset.state === "busy") show(""); },
    say(text) {                               // a note that stays until the next stream or change ("": it goes)
      if (!text && box().dataset.state !== "note") return;
      clearTimeout(noteTimer); show(text);
    },
    paused: () => (userPaused() ? "paused" : hidePaused ? "paused: tab hidden" : null),   // the status word
  };
})();
