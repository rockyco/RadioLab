// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 AlgoSilicon Ltd
// Radio Lab words: the one label pass of the page. A visitor reads a block by its title (the session header's
// ``title``), never its key; a port as its block's title and the port; a required block's reason as words (the chain
// kinds' ``needs``), never the hook that names it. Names no block, knob or demo.
"use strict";

const Words = (() => {
  const block = (name) => ((typeof S === "object" && S.spec && S.spec[name]) || {}).title || name;
  const port = (ref) => { const [b, p] = String(ref).split("."); return p ? `${block(b)} ${p.replace(/_/g, " ")}` : block(b); };
  const edge = (e) => `${port(e.src)} -> ${port(e.dst)}`;
  // a knob by its label in the session header, else its key's words (a stage knob the header does not list)
  const knob = (b, name) => ((((typeof S === "object" && S.knobs) || {})[b] || []).find((k) => k.name === name) || {}).label
    || String(name).replace(/_/g, " ");
  const needs = (kinds, name) => ((kinds || {}).needs || {})[name] || ((kinds || {}).required || {})[name] && "the demo is built on it" || "";
  // what a stream of a dtype carries, in words (core/block.py DTYPES): a port's tooltip and an edge's label read this
  const CARRIES = { u8: "bytes", c64: "complex samples", i16x2: "complex integer samples", f32: "real values", llr8: "soft bits",
    rec: "records" };
  const dtype = (d) => CARRIES[d] || d || "";
  // (a profile's picture may come in pieces of its own kind, not a frame in fragments)
  // a basis as the page's mark says it: the Python of this lab is a software model; every other basis by its own name
  const basis = (b) => String(b).split("+").map((x) => (x === "model" ? "software model" : x)).join(" + ");
  const brief = (b) => basis(b).replace("software model", "software");       // on a block's small badges
  // what one step of the stream is called: the session header's ``unit`` where the profile declares one, else "packet"
  const unit = () => (typeof S === "object" && S.header && S.header.unit) || "packet";
  const say = (s) => (unit() === "packet" ? s : String(s).replace(/packet/g, unit()).replace(/Packet/g, unit()[0].toUpperCase() + unit().slice(1))
    .replace(/pkt\/s/g, `${unit()}s/s`).replace(/\bframe/g, "picture").replace(/\bFrame/g, "Picture").replace(/fragment/g, "block"));
  return { unit, say, basis, brief, block, port, edge, knob, needs, dtype, CARRIES };
})();
