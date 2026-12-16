// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 AlgoSilicon Ltd
// Radio Lab demo menu: the demos this server offers (/api/demos), its own selected. Choosing another goes to where it
// runs. The list is the server's (its catalogue, and where a deployment says each other demo runs): the page names no
// demo itself, and their words go in as text. A server without the API keeps the menu hidden.
"use strict";

(() => {
  async function start() {
    let data;
    try {
      const r = await fetch("api/demos", { cache: "no-store" });
      if (!r.ok) return;
      data = await r.json();
    } catch (e) { return; }
    const pick = document.getElementById("demo");
    const own = data.demos.find((d) => d.id === data.current);
    pick.replaceChildren(...data.demos.map((d) => {
      const o = new Option(d.title, d.id, false, d.id === data.current);
      o.title = d.summary;
      return o;
    }));
    pick.title = own ? own.summary : "";
    pick.closest("label").hidden = false;
    pick.addEventListener("change", () => {
      const d = data.demos.find((x) => x.id === pick.value);
      if (d && d.id !== data.current) location.assign(d.url);
    });
    // back from another demo, a page restored from the cache shows this one again, not the one that was chosen
    window.addEventListener("pageshow", () => { pick.value = data.current; });
  }
  start();
})();
