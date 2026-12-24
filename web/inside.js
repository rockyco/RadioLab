// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 AlgoSilicon Ltd
// Radio Lab inside a block: any block whose session entry says ``inside`` opens into its stage graph (subgraph.js,
// /api/<block>/graph) in place of the chain and shows one stage's views (kinds.js). Inside the RX: model taps, the
// stage's RTL trace signals (only inside an active lease, after "trace this packet"), or "no public view"; a trace
// stays in the server's memory, and a lease that ends drops it. A graph that says ``traces: false`` offers none.
"use strict";

const Inside = (() => {
  let stage = null, lease = "no gateway", asked = 0, inflight = false, held = null;  // held: the traced packet
  let block = "rx", traces = true, caption = null;   // the block opened; whether its graph offers RTL traces
  let viewRequest = 0, minisRequest = 0, panelStage = null, stagePanels = [];
  // the open stage follows the stream: re-fetched at most once a second, unless the profile declares its own interval
  // (the session header's inside_refresh_s); every demo's request rate is its profile's choice, never raised for all
  const REFRESH_MS = 1000, refreshMs = () => 1000 * ((S.header && S.header.inside_refresh_s) || REFRESH_MS / 1000);
  // a picked cell, else the packet an RTL trace is held for (the stage graph stays on it), else the newest
  const packet = () => (S.pick != null ? S.pick : held != null ? held : S.lastPacket != null ? S.lastPacket : 0);

  function show(on) {
    if (!on) { viewRequest++; minisRequest++; }
    $("#inside").hidden = !on;
    document.querySelectorAll(".graph, #inspector").forEach((e) => { e.hidden = on; });
  }

  function setLease(state, traced) {
    lease = state;
    const active = state === "active";
    $("#in-lease").hidden = !traces;
    $("#in-lease").textContent = !traces ? "" : active ? "lease active: RTL traces available on request"
      : `lease: ${state === "no gateway" ? "none" : state}; RTL traces need an active lease`;
    $("#in-lease").title = "A lease is a booked, time-limited session on the lab's FPGA RTL service: while one is active, " +
      "a stage's RTL signals can be traced for a packet. Without one the stages show the model's views.";
    syncTrace();
    if (traced) Sub.setTraced(traced);
  }

  async function open(name = "rx", title = "RX-PHY") {
    show(true);
    if (name !== block) {
      stage = null; held = null; panelStage = null; stagePanels = [];
      $("#in-panels").replaceChildren();
      $("#in-name").textContent = $("#in-msg").textContent = "";
    }
    viewRequest++; minisRequest++;
    if (name !== block) $("#in-hint").hidden = true;
    block = name;
    const g = await Sub.open(pick, name);
    if (!g || name !== block || $("#inside").hidden) return;
    traces = g.traces !== false;
    const cap = $("#inside > .caption");   // the RX's caption, or the graph's own ``about``
    if (caption === null) caption = cap.innerHTML;
    if (g.about) {     // its own words, then what the dots on the stages mean and where a cut description is whole
      const dot = (b, t) => { const e = document.createElement("b"); e.className = "basis"; e.dataset.basis = b; e.textContent = t; return e; };
      cap.replaceChildren(g.about + " The dot on a stage says what made its plots: ", dot("model", "software model"), " ",
        dot("RTL", "RTL"), ". Click or tap a stage for its whole description and its views.");
    } else cap.innerHTML = caption;
    $("#inside").setAttribute("aria-label", `inside the ${title}`);
    $("#subsvg").setAttribute("aria-label", `${title} stage graph`);
    $("#in-title").textContent = `Inside the ${title}: ${g.nodes.length} processing stages`;
    setLease(g.lease, []);
    tuning();
    minis().catch(() => {});
    if (stage) pick(stage);
  }

  async function pick(id, quiet = false) {
    stage = id;
    if (!quiet) tuning();    // the stage's knobs at once; its views follow when they are fetched
    const pk = packet(), name = block, request = ++viewRequest;
    asked = performance.now();
    if (!quiet) $("#in-msg").textContent = "loading";
    const r = await fetch(api(`api/${name}/view?packet=${pk}&stage=${encodeURIComponent(id)}`), { cache: "no-store" });
    const v = await r.json();
    if (request !== viewRequest || $("#inside").hidden) return;
    $("#in-name").textContent = `${Sub.label(id)}, ${Words.unit()} ${v.packet ?? pk}`;   // the packet of the data drawn
    if (!r.ok) { $("#in-msg").textContent = v.error || r.status; return; }
    if (v.lease !== lease) {
      setLease(v.lease, v.lease === "active" ? null : []);
      tuning();
    }
    const fn = (Sub.graph().nodes.find((n) => n.id === id) || {}).function || "";
    const message = fn + ". " +
      (v.trace ? `RTL trace: ${v.trace.rtl}, request ${v.trace.request.case} seed ${v.trace.request.seed}, stride ${v.trace.stride_clocks} clocks.` : "");
    if ($("#in-msg").textContent !== message) $("#in-msg").textContent = message;
    renderPanels(name + "/" + id, v.views);
  }

  function renderPanels(key, views) {
    const box = $("#in-panels"), previous = panelStage === key ? stagePanels : [];
    const draws = [];
    stagePanels = Kinds.group(views).map((v, i) => {
      const identity = JSON.stringify([v.kind, v.basis, v.title, v.port]);
      const existing = previous[i]?.identity === identity ? previous[i].panel : null;
      const [panel, draw] = Kinds.panel(v, existing);
      const old = box.children[i];
      if (!old) box.append(panel);
      else if (old !== panel) old.replaceWith(panel);
      draws.push(draw);
      return { identity, panel };
    });
    while (box.children.length > stagePanels.length) box.lastElementChild.remove();
    panelStage = key;
    if (!S.renewed.has(block)) box.classList.remove("stale");
    draws.forEach((draw) => draw());   // paint the attached canvases before the browser presents this update
  }

  // called on every RX packet of the stream: the open stage's views follow the newest packet (or the picked cell,
  // whose data changes with each run), re-fetched at most once a refresh interval and never two at a time
  // the picked stage's knobs (the rx block's, from the session message) and the knobs tags on the stage nodes;
  // called on a pick and when a session message brings new knob values
  function tuning() {
    if ($("#inside").hidden) return;
    const ks = (S.knobs[block] || []).filter((k) => k.stage);
    const a = document.activeElement;
    if (!(a && $("#in-knobs").contains(a) && a.matches("input[type=number]")) && !S.dragging)
      Knobs.renderStage($("#in-knobs"), block, stage, ks, setKnob);
    const map = {};
    for (const k of ks) map[k.stage] = map[k.stage] === "moved" || String(k.value) !== String(k.default) ? "moved" : "has";
    Sub.setTuned(map);
  }

  function syncTrace() {   // tracing needs an active lease and the rtl backend (whose run replays the traced input)
    $("#in-trace").hidden = !traces || lease !== "active" || $("#backend").value !== "rtl";
  }

  let trailing = null;   // a throttled call leaves one trailing call: the last packet of a run is always fetched
  function refresh() {
    syncTrace();
    if (S.renewed.has(block)) return;      // the server still holds the old settings' run
    if ($("#inside").hidden) return;
    const wait = refreshMs() - (performance.now() - asked);
    if (inflight || wait > 0) {
      if (!trailing) trailing = setTimeout(() => { trailing = null; refresh(); }, Math.max(wait, 100));
      return;
    }
    inflight = true; asked = performance.now();
    Promise.allSettled([minis(), stage ? pick(stage, true) : null]).finally(() => { inflight = false; });
  }

  // the block's settings changed (app.js renew): what was asked of the old run is not shown when it lands, and a
  // stage's picture goes as the chain's does
  // (``refusable``: restore() brings it back if the server refuses the change)
  function renew(blocks, refusable = false) {
    if (!blocks.includes(block) || $("#inside").hidden) return;
    viewRequest++; minisRequest++;
    document.querySelectorAll("#in-panels canvas").forEach((cv) => {
      const had = cv.stageMedia;
      if (!refusable) cv.stageBefore = null;
      if (!had || !had.fragments) return;
      if (refusable) cv.stageBefore = had;
      Media.draw(cv, cv.stageMedia = { pending: true }, () => {});
    });      // a frame as sent stays: the block's own change replaces it
    $("#in-panels").classList.add("stale");       // the rest of the stage is the old run's until it is fetched again
  }

  function restore() {        // the change was refused: the stage is still the run's own
    const box = $("#in-panels");
    if (!box.classList.contains("stale")) return;
    box.querySelectorAll("canvas").forEach((cv) => {
      const m = cv.stageBefore;
      if (!m || !cv.stageMedia.pending) return;
      cv.stageMedia = m; cv.stageBefore = null;
      Media.draw(cv, m, function draw() { if (cv.isConnected && cv.stageMedia === m) Media.draw(cv, m, draw); });
    });
    box.classList.remove("stale");
  }

  async function minis() {   // every stage node's mini-plot, one request for all of them
    const request = ++minisRequest;
    const r = await fetch(api(`api/${block}/minis?packet=${packet()}`), { cache: "no-store" });
    if (!r.ok) return;
    const m = await r.json();
    if (request !== minisRequest || $("#inside").hidden) return;
    held = m.held && m.held.length ? m.held[0] : null;
    $("#in-hint").textContent = m.hint || ""; $("#in-hint").hidden = !m.hint;   // where more of the stages are at work
    Sub.setMinis(m.minis, m.rtl, m.made);
  }

  async function trace() {
    const pk = packet();
    $("#in-trace").disabled = true;
    $("#in-msg").textContent = `tracing packet ${pk} on the RTL (this takes a while)`;
    let msg = null;
    try {
      const r = await fetch(api(`api/${block}/trace?packet=${pk}`), { method: "POST", cache: "no-store" });
      const t = await r.json();
      if (t.state !== "ok") {
        msg = `no trace: ${t.message || t.state}`;
        setLease(t.state === "lease expired" ? t.state : lease, []);
      } else {
        Sub.setTraced(t.stages || []);
        held = t.packet;                    // the stage graph stays on the traced packet
        await minis().catch(() => {});
      }
      if (stage) await pick(stage);
      if (msg) $("#in-msg").textContent = msg;
    } finally { $("#in-trace").disabled = false; }
  }

  function wire() {
    $("#in-close").addEventListener("click", () => show(false));
    $("#in-fit").addEventListener("click", () => Sub.fit());
    $("#in-trace").addEventListener("click", trace);
  }

  return { tuning, open, pick, trace, wire, packet, refresh, renew, restore, block: () => block };
})();
Inside.wire();
