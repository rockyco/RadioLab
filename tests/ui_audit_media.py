# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The media panels follow the stream, for tests/ui_audit.py: under an image source, sampled over two runs, every block
with a media view draws a picture in its PANEL (not only its mini), and once a picture shows it never leaves (a
receiving block keeps the last whole frame while the next one's fragments arrive); a block's per-packet tiles grow
into a history across the runs and their count caption rises; under a video the captions' frame index counts up.
Names no block: it reads the blocks whose views the page holds (a media view, a tiles view)."""
import re
import time

# the panel canvas above its strip: opaque pixels, and those that are not the lost panel's grey or its white text
PIXELS = """((name) => { const c = document.querySelector(`.panel[data-block="${name}"][data-view="media"] canvas`);
  if (!c || !c.width || !c.height) return null;
  const h = Math.max(1, c.height - Math.ceil(20 * (window.devicePixelRatio || 1)));
  const d = c.getContext('2d').getImageData(0, 0, c.width, h).data; let opaque = 0, picture = 0;
  for (let i = 0; i < d.length; i += 4) {
    if (!d[i + 3]) continue;
    opaque++;
    if (!(d[i] === d[i + 1] && d[i + 1] === d[i + 2] && d[i] >= 136)) picture++; }
  const cap = c.closest('.panel').querySelector('.caption');
  return {opaque, picture, area: c.width * h, cap: cap ? cap.textContent : ''}; })"""
MEDIA = "Object.keys(S.blocks).filter((n) => S.blocks[n].views.media)"
TILES = "Object.keys(S.blocks).filter((n) => S.blocks[n].views.tiles)"
FRAME = re.compile(r"frame (\d+)", re.I)


def _sample(E, name, seconds, every=0.25):
    E(f"select('{name}')")
    time.sleep(1.0)
    out, t0 = [], time.time()
    while time.time() - t0 < seconds:
        out.append(E(f"{PIXELS}('{name}')") or {"opaque": 0, "picture": 0, "area": 1, "cap": ""})
        time.sleep(every)
    return out


def _shows(s) -> bool:
    return s["picture"] > 0.02 * s["area"]


def panels(E, ok, be, seconds=6.0):
    """Every media block's panel draws a picture over two image runs, and keeps one once it has shown one."""
    names = E(MEDIA) or []
    ok(f"[{be}] [media] blocks with a media view", bool(names), str(names))
    for name in names:
        got = _sample(E, name, seconds)
        first = next((i for i, s in enumerate(got) if _shows(s)), None)
        gaps = 0 if first is None else sum(not _shows(s) for s in got[first:])
        ok(f"[{be}] [media] {name} panel shows the picture and keeps it over two runs", first is not None and not gaps,
           f"{len(got)} samples, first picture at {first}, {gaps} without one after it; last caption "
           f"{got[-1]['cap'][:70]!r}")


def tiles(E, ok, be, seconds=6.0):
    """A tiles view is a history across the runs: more tiles kept, up to the cap; its caption counts the current run,
    the session header's tally where the header has one (review 5, finding 4: the same count as Compare)."""
    for name in E(TILES) or []:
        E(f"select('{name}')")
        time.sleep(1.0)
        read = ("[S.blocks['%s'].views.tiles.size, (document.querySelector('.panel[data-block=\"%s\"][data-view=\"tiles\"]"
                " .caption') || {}).textContent || '']" % (name, name))
        n0, c0 = E(read)
        time.sleep(seconds)
        n1, c1 = E(read)
        k0, k1 = (int((re.search(r"\d+", c) or [0])[0]) for c in (c0, c1))
        cap = E("typeof TILES === 'number' ? TILES : 0") or 0        # the page's history length (app.js)
        run = E("S.header && S.header.tally ? S.header.tally.packets : null")   # the run's own count, when stated
        grows = n1 > n0 or n1 == cap                                         # the history keeps more, to the cap
        # the caption leads with the run's own count (its first number), mid-pass too; a header without one counts
        # as it plays
        counted = k1 == run if run is not None else k1 >= k0
        ok(f"[{be}] [media] {name} tiles keep a history across runs (more kept up to the cap; the caption counts the run)",
           grows and n1 <= cap and counted, f"kept {n0} -> {n1} (cap {cap}); caption count {k0} -> {k1}, run {run}; "
           f"{c1[:70]!r}")


def video(E, ok, be, set_knob, seconds=30.0):
    """Under a video source the media captions' frame index takes more than one value."""
    # a block's knobs are on screen only while it is selected: select the source first, or the set finds no group and
    # does nothing (the image stays, its caption 'Frame 1 of 1', and the check sampled that)
    E("select('source')"); time.sleep(1.0)
    m = set_knob("data", "video", group="source knobs")
    if m[1]:
        return ok(f"[{be}] [media] source.data -> video", False, m[0][:90])
    t0 = time.time()       # the video's first run takes a while to compute: wait for a view of more than one frame
    while time.time() - t0 < 90 and not E("Object.values(S.blocks).some((b) => b.views.media && b.views.media.frames > 1)"):
        time.sleep(1)
    came = bool(E("Object.values(S.blocks).some((b) => b.views.media && b.views.media.frames > 1)"))
    ok(f"[{be}] [media] the video arrives (a media view of more than one frame within 90 s)", came)
    if not came:
        E("select('source')"); time.sleep(1.0)
        return set_knob("data", "image", group="source knobs")
    seen = {}
    for name in E(MEDIA) or []:
        seen[name] = set()
    t0 = time.time()
    while time.time() - t0 < seconds and seen:
        for name in seen:
            E(f"select('{name}')")
            time.sleep(0.4)
            cap = (E(f"{PIXELS}('{name}')") or {}).get("cap", "")
            hit = FRAME.search(cap)
            if hit:
                seen[name].add(int(hit[1]))
        if all(len(v) > 1 for v in seen.values()):
            break
    ok(f"[{be}] [media] under a video the frame index counts up", bool(seen) and all(len(v) > 1 for v in seen.values()),
       ", ".join(f"{n} {sorted(v)}" for n, v in seen.items()))
    E("select('source')"); time.sleep(1.0)
    set_knob("data", "image", group="source knobs")


def live(E, ok, be, set_knob):
    panels(E, ok, be)
    tiles(E, ok, be)
    video(E, ok, be, set_knob)
