// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 AlgoSilicon Ltd
// Radio Lab knobs: the selected block's knobs as the session message specifies them (type, range or allowed
// values, value; a greyed value or knob carries its reason), drawn as the control that suits each one:
//   a number with a range        -> a slider (drag; the value goes when it is released) beside an exact-value box
//   a choice of up to 5 values   -> a row of buttons, the current one pressed
//   a choice of more numbers     -> a slider that steps through the allowed values (a greyed one is skipped)
//   on or off (type bool)        -> a switch alone
//   anything else                -> a list or a number box
// An RX stage knob (it names its ``stage``) sits in a box of its stage's own, says what it does on hover and shows
// its default when it is away from it; ``renderStage`` draws one stage's knobs inside the RX.
// A knob with an ``enable`` ({off, on}) carries a switch as well: off sends its off value, on restores the value it
// had (else ``on``). A change sends {"cmd": "set", block, param, value}; the server validates it and answers with a
// status message. Each knob's element carries data-knob (the param) and data-kind, which the UI audit drives.
"use strict";

const Knobs = (() => {
  const remembered = {};   // "block.param" -> the value an enabled knob had when it was switched off

  const isNum = (a) => typeof a === "number" && Number.isFinite(a);
  function show(v, k) {   // a readable value: CFO in kHz, at most 6 significant digits
    const n = Number(v);
    if (v === "" || v == null || !Number.isFinite(n)) return String(v ?? "");
    if (k.unit === "Hz" && Math.max(Math.abs(k.min ?? 0), Math.abs(k.max ?? 0), Math.abs(n)) >= 1e4)
      return Plots.sig(n / 1e3, 4, "kHz");
    return Plots.sig(n, 6, k.unit);
  }
  const word = (k, a) => String((k.labels || {})[a] ?? a);   // a value's label (a capture's title), else the value
  const el = (tag, cls, attrs) => Object.assign(document.createElement(tag), cls ? { className: cls } : {}, attrs || {});

  function slider(k, send, steps) {   // steps: the allowed values when the knob is a choice of numbers
    const box = el("div", "slide");
    const range = el("input", "", { type: "range" });
    const exact = el("input", "exact", { type: steps ? "text" : "number" });
    const why = k.disabled || {};
    if (steps) {
      Object.assign(range, { min: 0, max: steps.length - 1, step: 1,
                             value: Math.max(0, steps.findIndex((a) => String(a) === String(k.value))) });
      Object.assign(exact, { readOnly: true, tabIndex: -1 });
    } else {
      Object.assign(range, { min: k.min, max: k.max, step: k.step, value: k.value });
      Object.assign(exact, { min: k.min, max: k.max, step: k.step, value: k.value });
      exact.setAttribute("aria-label", `${k.label}, exact value`);
    }
    const current = () => (steps ? steps[Number(range.value)] : Number(range.value));
    const readout = () => {
      const v = current();
      exact.value = steps ? show(v, k) + (why[v] ? " (n/a)" : "") : String(v);
      range.title = show(v, k) + (why[v] ? ` (greyed: ${why[v]})` : "");
      range.setAttribute("aria-valuetext", show(v, k));
    };
    readout();
    range.addEventListener("input", readout);   // the readout follows the drag; nothing is sent until release
    range.addEventListener("change", () => {
      if (steps && why[current()]) {           // a greyed choice: go to the nearest one that is offered
        const i = Number(range.value);
        const ok = steps.map((a, j) => j).filter((j) => !why[steps[j]]).sort((a, b) => Math.abs(a - i) - Math.abs(b - i));
        if (!ok.length) return;
        range.value = ok[0]; readout();
      }
      send(steps ? String(current()) : current());
    });
    if (!steps) exact.addEventListener("change", () => { range.value = exact.value; send(Number(exact.value)); });
    range.name = k.name;
    box.append(range, exact);
    return [box, [range, exact]];
  }

  function buttons(k, send) {
    const row = el("div", "seg", { role: "radiogroup" });
    row.setAttribute("aria-label", k.label);
    const items = k.allowed.map((a) => {
      // a value read by its label where the knob gives one (its tip on hover), else by itself
      const b = el("button", "", { type: "button", textContent: word(k, a), name: k.name, value: String(a) });
      const tip = (k.tips || {})[a];
      if (tip) b.title = tip;
      const why = (k.disabled || {})[a];
      const on = String(a) === String(k.value) || (isNum(a) && Number(k.value) === a);
      b.setAttribute("role", "radio"); b.setAttribute("aria-checked", on ? "true" : "false");
      if (on) b.classList.add("on");
      if (why) { b.disabled = true; b.title = `greyed: ${why}`; }
      b.addEventListener("click", () => { if (!on) send(String(a)); });
      return b;
    });
    row.append(...items);
    return [row, items];
  }

  function control(k, block, onSet) {
    const wrap = el("div", "knob");   // not a <label>: a click on its text would press its first button
    wrap.dataset.knob = k.name;
    const head = el("span", "khead");
    head.append(el("span", "kname", { textContent: k.label + (k.unit ? ` (${k.unit})` : "") }));
    wrap.append(head);
    const send = (v) => onSet(k.name, v);
    let body, parts, kind;
    const span = k.type !== "enum" && k.type !== "bool" ? (k.max - k.min) / (k.step || 1) : 0;
    if (k.type === "bool") {
      const sw = el("button", "switch" + (k.value ? " on" : ""), { type: "button", name: k.name, value: String(!!k.value) });
      sw.setAttribute("role", "switch"); sw.setAttribute("aria-checked", k.value ? "true" : "false");
      sw.title = `${k.label}: ${k.value ? "on" : "off"}`;
      sw.addEventListener("click", () => send(!k.value));
      head.append(sw);
      [body, parts, kind] = [null, [sw], "switch"];
    } else if (k.type === "upload") {   // a file the page encodes (media.js) and sends whole as one command
      const input = el("input", "", { type: "file", accept: k.accept, name: k.name });
      input.addEventListener("change", () => {
        const f = input.files && input.files[0];
        if (!f) return;
        Media.encode(f, k).then(send, (e) => { const r = wrap.querySelector(".reason") || el("span", "reason"); r.textContent = e.message; wrap.append(r); });
      });
      [body, parts, kind] = [input, [input], "upload"];
    } else if (k.type === "camera") {   // the page's camera (media.js): capture sends one frame, live the next as each is received
      const row = el("div", "camrow");   // a live shot may land after a re-render: it touches only a panel still shown
      const fail = (e) => {
        Media.setLive(null);
        if (!wrap.isConnected) return;
        const r = wrap.querySelector(".reason") || el("span", "reason"); r.textContent = e.message; wrap.append(r);
      };
      const shot = () => Media.grab(k).then((v) => { if (row.isConnected && !row.contains(Media.preview())) row.append(Media.preview()); send(v); }, fail);
      const cap = el("button", "", { type: "button", name: k.name, textContent: "capture" });
      cap.addEventListener("click", shot);
      const sw = el("button", "switch" + (Media.isLive() ? " on" : ""), { type: "button", name: k.name + "_live" });
      sw.setAttribute("role", "switch"); sw.setAttribute("aria-checked", Media.isLive() ? "true" : "false");
      sw.title = "live: the next frame goes when the last one has been received";
      sw.setAttribute("aria-label", "live camera");
      sw.addEventListener("click", () => {
        const on = !Media.isLive();
        Media.setLive(on ? shot : null);
        sw.classList.toggle("on", on); sw.setAttribute("aria-checked", on ? "true" : "false");
        if (on) shot();
      });
      head.append(sw);
      row.append(cap);
      if (Media.preview()) row.append(Media.preview());
      [body, parts, kind] = [row, [cap, sw], "camera"];
    } else if (k.type === "enum" && k.allowed.length <= 5) {
      [body, parts] = buttons(k, send); kind = "buttons";
    } else if (k.type === "enum" && k.allowed.every(isNum) && !k.labels) {   // labelled numbers (a packet's title): a list
      [body, parts] = slider(k, send, k.allowed); kind = "steps";
    } else if (k.type === "enum") {
      const input = el("select", "", { name: k.name });
      for (const a of k.allowed) {
        const why = (k.disabled || {})[a];
        const o = new Option(why ? `${word(k, a)} (n/a)` : word(k, a), String(a));
        if (why) { o.disabled = true; o.title = why; } else if ((k.tips || {})[a]) o.title = k.tips[a];
        input.append(o);
      }
      input.value = String(k.value);
      input.addEventListener("change", () => send(input.value));
      [body, parts, kind] = [input, [input], "list"];
    } else if (span <= 20000) {
      [body, parts] = slider(k, send); kind = "slider";
    } else {
      const input = el("input", "", { type: "number", min: k.min, max: k.max, step: k.step, value: k.value, name: k.name });
      input.addEventListener("change", () => send(Number(input.value)));
      [body, parts, kind] = [input, [input], "number"];
    }
    wrap.dataset.kind = kind;
    if (kind !== "buttons") parts[0].setAttribute("aria-label", k.label);
    if (body) wrap.append(body);
    if (k.what) head.title = k.what;
    if (k.enable && !k.locked) {   // the switch: off sends the off value; on brings back the value it had
      const key = `${block}.${k.name}`, off = Number(k.value) === Number(k.enable.off);
      const sw = el("button", "switch" + (off ? "" : " on"), { type: "button" });
      sw.setAttribute("role", "switch"); sw.setAttribute("aria-checked", off ? "false" : "true");
      sw.setAttribute("aria-label", `${k.label} on/off`);
      sw.title = off ? `${k.label} is off: switch it on` : `switch ${k.label} off`;
      sw.addEventListener("click", () => {
        if (off) send(remembered[key] ?? k.enable.on);
        else { remembered[key] = k.value; send(k.enable.off); }
      });
      head.append(sw);
      if (off) wrap.classList.add("off");
    }
    const reasons = [k.locked, ...Object.entries(k.disabled || {}).map(([v, r]) => `${v}: ${r}`)].filter(Boolean);
    if (k.locked) { parts.forEach((p) => { p.disabled = true; }); wrap.classList.add("locked"); }
    if (k.note) reasons.push(k.note);
    if (k.default !== undefined && !k.locked && String(k.value) !== String(k.default))
      reasons.unshift(`default ${k.type === "bool" ? (k.default ? "on" : "off") : show(k.default, k)}`);
    if (k.default !== undefined && String(k.value) !== String(k.default)) wrap.classList.add("moved");
    if (reasons.length) {
      const r = el("small", "reason");
      r.textContent = k.locked ? k.locked : reasons.slice(0, 2).join("; ") + (reasons.length > 2 ? " ..." : "");
      r.title = reasons.join("\n");
      wrap.append(r);
    }
    return wrap;
  }

  function render(root, block, knobs, viewKnobs, onSet, title) {
    root.replaceChildren();
    const label = (title || block).split(" (")[0];   // the block's short title: "TX-PHY", "MAC RX", "Channel"
    const group = (id, list, target, shown = id) => {
      if (!list || !list.length) return;
      const f = el("fieldset", "knobgroup");
      f.dataset.group = id;                           // the stable id (block name); the legend is the title shown
      f.append(el("legend", "", { textContent: shown }),
               ...list.map((k) => control(k, target, (param, value) => onSet(target, param, value))));
      root.append(f);
    };
    const plain = (knobs || []).filter((k) => !k.stage);
    group(`${block} knobs`, plain, block, `${label} knobs`);
    for (const st of [...new Set((knobs || []).filter((k) => k.stage).map((k) => k.stage))]) {
      const list = knobs.filter((k) => k.stage === st);
      group(`${block} stage: ${st}`, list, block, `${label}: ${stageLabel(list)}`);   // the stage's name, never its id
    }
    group("view settings", viewKnobs, "views");
  }

  // a stage's name as a visitor reads it: the knob spec's stage_label (the stage graph's label), else its words
  const stageLabel = (list) => list[0].stage_label || String(list[0].stage).replace(/[_/]/g, " ");

  // one RX stage's knobs, inside the RX beside its views; nothing when the stage has none
  function renderStage(root, block, stage, knobs, onSet) {
    root.replaceChildren();
    const list = (knobs || []).filter((k) => k.stage === stage);
    if (!list.length) return;
    const f = el("fieldset", "knobgroup");
    f.append(el("legend", "", { textContent: `${stageLabel(list)} knobs` }),
             ...list.map((k) => control(k, block, (param, value) => onSet(block, param, value))));
    root.append(f);
  }

  return { render, renderStage };
})();
