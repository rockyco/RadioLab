// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 AlgoSilicon Ltd
// The TX source data in the page: what a customer chooses is encoded here (JPEG frames, the webcam link's form), and
// a sent or received frame is decoded here. The server never parses a media file: it carries JPEG bytes as
// 802.11 MPDUs (radiolab/demos/wifi_media.py) and hands back the bytes it reassembled, lost fragments as 0x80.
const Media = (() => {
  const MAX_W = 320, MAX_H = 240, VIDEO_W = 160, VIDEO_H = 120, VIDEO_S = 4;

  // grow: a drawn picture scales up to its canvas (pixels kept sharp); an encoded one only ever shrinks
  function fitSize(w, h, mw, mh, grow = false) { const k = Math.min(grow ? Infinity : 1, mw / w, mh / h); return [Math.max(1, Math.round(w * k)), Math.max(1, Math.round(h * k))]; }

  function jpeg(canvas, q) {
    return new Promise((ok) => canvas.toBlob((b) => b.arrayBuffer().then((a) => ok(new Uint8Array(a))), "image/jpeg", q));
  }
  function b64(u8) { let s = ""; for (let i = 0; i < u8.length; i += 0x8000) s += String.fromCharCode(...u8.subarray(i, i + 0x8000)); return btoa(s); }

  // frames drawn by draw(ctx, w, h) at w x h; quality and then size step down until the total fits max_bytes
  async function encodeFrames(n, w, h, drawFrame, maxBytes) {
    for (let scale = 1; scale >= 0.25; scale /= 1.4) {
      const cw = Math.max(16, Math.round(w * scale)), ch = Math.max(12, Math.round(h * scale));
      const c = document.createElement("canvas"); c.width = cw; c.height = ch;
      const ctx = c.getContext("2d");
      for (const q of [0.8, 0.6, 0.45, 0.3]) {
        const out = [];
        for (let i = 0; i < n; i++) { await drawFrame(ctx, cw, ch, i); out.push(await jpeg(c, q)); }
        if (out.reduce((a, f) => a + f.length, 0) <= maxBytes) return out;
      }
    }
    throw new Error("could not fit the file in the upload limit");
  }

  async function encode(file, k) {
    if (file.type.startsWith("image/")) {
      const bmp = await createImageBitmap(file);
      const [w, h] = fitSize(bmp.width, bmp.height, MAX_W, MAX_H);
      const frames = await encodeFrames(1, w, h, (ctx, cw, ch) => ctx.drawImage(bmp, 0, 0, cw, ch), k.max_bytes);
      return { kind: "image", frames: frames.map(b64) };
    }
    if (file.type.startsWith("video/")) {
      const v = document.createElement("video");
      v.muted = true; v.preload = "auto"; v.src = URL.createObjectURL(file);
      await new Promise((ok, bad) => { v.onloadeddata = ok; v.onerror = () => bad(new Error("this video does not play here")); });
      const span = Math.min(v.duration || 1, VIDEO_S), n = k.max_frames;
      const [w, h] = fitSize(v.videoWidth, v.videoHeight, VIDEO_W, VIDEO_H);
      const seek = (t) => new Promise((ok) => { v.onseeked = ok; v.currentTime = t; });
      const frames = await encodeFrames(n, w, h, async (ctx, cw, ch, i) => { await seek((span * i) / n); ctx.drawImage(v, 0, 0, cw, ch); }, k.max_bytes);
      URL.revokeObjectURL(v.src);
      return { kind: "video", frames: frames.map(b64) };
    }
    throw new Error("choose an image or a video file");
  }

  // The page's camera (the webcam source): one stream per page, opened on the first capture (the browser allows it
  // on localhost or HTTPS only). A capture is one JPEG of the current picture at the video's size; live sends the
  // next capture when the run's last packet has been received, so the camera's rate follows the chain's.
  let cam = null, live = null;
  async function camera() {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia)
      throw new Error("the browser allows a camera on localhost or HTTPS only");
    if (cam) return cam;
    const v = document.createElement("video");
    v.muted = true; v.playsInline = true; v.className = "campreview";
    v.srcObject = await navigator.mediaDevices.getUserMedia({ video: true, audio: false });
    await v.play();
    return (cam = v);
  }
  async function grab(k) {
    const v = await camera();
    const [w, h] = fitSize(v.videoWidth, v.videoHeight, VIDEO_W, VIDEO_H);
    const frames = await encodeFrames(1, w, h, (ctx, cw, ch) => ctx.drawImage(v, 0, 0, cw, ch), k.max_bytes);
    return { kind: "webcam", frames: frames.map(b64) };
  }
  const preview = () => cam;
  const isLive = () => !!live;
  function setLive(fn) { live = fn; }
  function received() { if (live) live(); }

  // a frame's JPEG bytes, decoded once; every canvas that drew it while it decoded (a node's mini, its panel, the
  // large view) is redrawn when the decode lands
  function bitmap(v, redraw, key) {
    if (v._bmp === undefined) {
      v._bmp = null; v._wait = new Map();
      const land = (b) => { v._bmp = b; const w = [...v._wait.values()]; v._wait = null; w.forEach((f) => f()); };
      createImageBitmap(new Blob([v.data], { type: "image/jpeg" })).then(land, () => land("undecodable"));
    }
    if (v._bmp === null && redraw) v._wait.set(key || redraw, redraw);
    return v._bmp;
  }

  // A received frame (it carries ``fragments``) is a picture only when every fragment arrived; while the next frame's
  // fragments come in, or when it ends with some lost, the page keeps the last whole frame that decoded on screen
  // (``prev``) and draws the incoming frame's cells under it; never a grey panel while a good picture exists. ``arrived`` the cells placed so far (the first ones).
  const whole = (v) => !v.fragments || v.fragments.every((s) => s === "ok");
  const arrived = (v) => (v.fragments ? Math.min(v.arrived ?? v.fragments.length, v.fragments.length) : 0);
  const lostOf = (v) => (v.fragments || []).slice(0, arrived(v)).filter((s) => s !== "ok" && s !== "held").length;
  const heldOf = (v) => (v.fragments || []).slice(0, arrived(v)).filter((s) => s === "held").length;   // here, its MSDU not whole yet
  function follow(prev, next) {
    if (!prev || prev.pending) return next;     // a frame as sent keeps the last one too, for the moment its own decode takes
    const keep = (whole(prev) || prev.drawable) && prev._bmp !== "undecodable" ? prev : prev.prev;
    if (keep && keep._bmp instanceof ImageBitmap) keep.prev = null;   // a decoded picture needs nothing behind it
    next.prev = keep || null;
    return next;
  }
  function picture(v, redraw, key) {    // the frame drawn for v: v itself when whole and decoded, else the kept one
    for (let o = v, depth = 0; o && depth < 4; o = o.prev, depth++) {
      if (o.fragments && !whole(o) && !o.drawable) continue;   // drawable: the server drew what arrived, grey where it is missing
      const b = bitmap(o, redraw, key);
      if (b instanceof ImageBitmap) return o;
    }
    return null;
  }

  // The frame's fragments as a strip of cells under the picture: ``cut`` their byte lengths (a cell's width its
  // bytes, labelled sequence/fragment number (``seqs``, ``frags``) when it fits), ``fragments`` each one's state: "ok"
  // arrived (green), "held" arrived and waiting for the rest of its MSDU (light green), "lost" (grey, filled with 0x80), not yet in (pale); a cut without states is the frame as sent
  // (blue). The canvas records the cell, lost and pending counts (data-cells, data-lost, data-wait), the frame drawn
  // and what it is (data-shows: "frame" this one, "kept" the last whole one, "lost" no picture) for the page audit.
  const FILL = { ok: "#2ca02c", held: "#a5d6a7", lost: "#888", sent: "#1f77b4", wait: "#d4d4d4" };
  function strip(ctx, v, W, H, h) {
    const n = (v.cut || v.fragments).length, w = v.cut || v.fragments.map(() => 1), got = arrived(v);
    const total = w.reduce((a, b) => a + b, 0) || 1;
    ctx.font = "9px sans-serif"; ctx.textAlign = "center"; ctx.textBaseline = "middle";
    let x = 0;
    for (let i = 0; i < n; i++) {
      const cw = (W * w[i]) / total, s = !v.fragments ? "sent" : i >= got ? "wait" : v.fragments[i];
      ctx.fillStyle = FILL[s] || FILL.lost;
      ctx.fillRect(x + 0.5, H - h, Math.max(cw - 1, 1), h);
      if (h >= 12) {
        const label = v.seqs ? `${v.seqs[i]}/${v.frags[i]}` : `${i}`;
        const fit = [label, `${i}`].find((t) => ctx.measureText(t).width + 4 <= cw);
        if (fit) { ctx.fillStyle = s === "wait" || s === "held" ? "#333" : "#fff"; ctx.fillText(fit, x + cw / 2, H - h / 2); }
      }
      x += cw;
    }
    return n;
  }

  function draw(canvas, v, redraw) {
    const dpr = window.devicePixelRatio || 1, W = canvas.clientWidth, H = canvas.clientHeight;
    canvas.width = Math.round(W * dpr); canvas.height = Math.round(H * dpr);
    const ctx = canvas.getContext("2d"); ctx.setTransform(dpr, 0, 0, dpr, 0, 0); ctx.clearRect(0, 0, W, H);
    if (!v) return;
    if (v.pending) {      // the settings changed (app.js renew): the old picture is gone, the new run's is on its way
      ctx.fillStyle = "#888"; ctx.fillRect(0, 0, W, H);
      ctx.fillStyle = "#fff"; ctx.font = "9px sans-serif"; ctx.textAlign = "center"; ctx.textBaseline = "middle";
      ["settings changed:", "receiving a new picture"].forEach((s, i) => ctx.fillText(s, W / 2, H / 2 + (i - 0.5) * 13, W - 8));
      Object.assign(canvas.dataset, { cells: 0, lost: 0, wait: 0, frame: "", shows: "pending" });
      return;
    }
    const cells = v.cut || v.fragments, strip_h = cells ? (H >= 120 ? 14 : 6) : 0, pic = picture(v, redraw, canvas);
    v._shown = pic;
    let shows = pic === v ? "frame" : pic ? "kept" : "";
    if (pic) {
      const bmp = pic._bmp, [w, h] = fitSize(bmp.width, bmp.height, W, H - strip_h - 4, true);
      ctx.imageSmoothingEnabled = false;
      ctx.drawImage(bmp, (W - w) / 2, (H - strip_h - 4 - h) / 2, w, h);
    } else if (!whole(v) || v._bmp === "undecodable") {   // no picture yet: say why (never over a good picture)
      shows = "lost";
      ctx.fillStyle = "#888"; ctx.fillRect(0, 0, W, H - strip_h);
      ctx.fillStyle = "#fff"; ctx.textAlign = "center"; ctx.textBaseline = "middle";
      const n = v.fragments ? v.fragments.length : 0, j = arrived(v);
      const said = v.fragments && j < n ? [Words.say(`rebuilding frame ${v.frame + 1}:`), Words.say(`${j - lostOf(v)} of ${n} fragments in`)]
        : [Words.say("frame lost:"), lostOf(v) ? Words.say(`${lostOf(v)} of ${n} fragments lost`) : "the JPEG does not decode"];
      // the whole sentence where it fits, else two lines (a node's mini-plot is ~140 px wide)
      const say = [said.join(" ")], mid = (H - strip_h) / 2;
      if (ctx.measureText(say[0]).width > W - 8) say.splice(0, 1, ...said);
      say.forEach((s, i) => ctx.fillText(s, W / 2, mid + (i - (say.length - 1) / 2) * 13, W - 8));
    }
    canvas.dataset.cells = cells ? strip(ctx, v, W, H, strip_h) : 0;
    canvas.dataset.lost = lostOf(v);
    canvas.dataset.wait = v.fragments ? v.fragments.length - arrived(v) : 0;
    canvas.dataset.frame = v.frame; canvas.dataset.shows = shows;
  }

  // The caption: "Frame k of N · run r" (k from 1; the run the page's session counter), then what this frame is: as
  // sent, or for a received frame how far its rebuild got and which picture is on screen; then the server's ``say``.
  function caption(v) {
    if (v.pending) return "The settings changed: the old picture is cleared, a new one is being received.";
    const head = `Frame ${v.frame + 1} of ${v.frames || 1}${v.run ? ` · run ${v.run}` : ""}`;
    if (!v.fragments) return Words.say(`${v.label ? `${v.label}. ` : ""}${head}: ${v.say || ""}`);   // a passthrough's label
    const n = v.fragments.length, j = arrived(v), lost = lostOf(v), pic = v._shown;
    const state = j < n ? `rebuilding frame ${v.frame + 1}: ${j - lost} of ${n} fragments in` + (heldOf(v) ? `, ${heldOf(v)} of them held until their MSDU is whole` : "") + (lost ? `, ${lost} lost` : "")
      : lost ? `ended with ${lost} of ${n} fragments lost` : `all ${n} fragments in`;
    // (an earlier message of this same frame on screen, while the newest decodes, is still this frame)
    const kept = pic && pic !== v && !(pic.frame === v.frame && pic.run === v.run);
    const on = kept ? `; the picture is frame ${pic.frame + 1} of run ${pic.run}, the last that ${whole(pic) ? "arrived whole" : `could be drawn, with ${arrived(pic) - lostOf(pic)} of its ${pic.fragments.length} fragments`}`
      : !pic && j === n && lost ? "; no frame has arrived whole yet" : "";
    // a reproduction's label first (check (a), reproduces {of: X}): "equals X (decoded)", or the difference flagged
    // (one still being rebuilt is no reproduction yet: nothing to compare)
    return Words.say(`${v.label && j === n ? `${v.label}. ` : ""}${head}: ${state}${on}. The frame ${v.say || ""}`);
  }

  return { encode, draw: Plots.keep(draw), caption, follow, grab, preview, isLive, setLive, received };
})();
