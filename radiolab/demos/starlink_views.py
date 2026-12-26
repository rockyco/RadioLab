# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""What each block of the satellite internet downlink demo shows, and says."""
from __future__ import annotations

import math

import numpy as np

from ..flow import analyzer, jpeg_repair, media
from ..models import starlink as SAT
from ..models.earth import EARTH_M, LIGHT
from ..views import compute
from . import starlink_rtl as RTL

PLAIN, TRUTH, FOUND, OTHER = 0, 1, 2, 3
SPAN_S = 180                               # the pass is followed this long before and after overhead
FRAME_MS, SLOTS = 302 * 2112 / 480e6 * 1e3, 302
SYMBOLS = 1500
EDGE = 1.375                               # the page's constellation plot reaches this far
REACH_KHZ = 480e3 / 256 / 2                # the opening pattern repeats every 256 samples: a shift beyond half a turn between two reads as another
CREDIT = "Picture: NASA (crew of STS-132)."
PAPER = "Humphreys, Iannucci, Komodromos and Graff, Signal Structure of the Starlink Ku-Band Downlink (2023), arXiv:2210.11578"
AT = {"min": -float(SPAN_S), "max": float(SPAN_S), "unit": "s", "label": "time from overhead"}
MS = {"min": 0.0, "max": round(FRAME_MS, 2), "unit": "ms", "label": "time in the frame"}
PANELS = {
    "picture/media": ["Picture sent", "Cut into pieces, one a codeword."],
    "frame/segments": ["One frame", "What the frame holds, in the order it is sent."],
    "sky/plan": ["The pass, from the side", "The ground, the dish and the satellite on its orbit, to scale. The line is the signal's path."],
    "sky/timeline": ["Frequency shift over the pass", "Calculated from the orbit: the signal arrives high while the satellite comes closer, and low once it moves away."],
    "sky/estimates": ["At this moment", "From the orbit and your settings. The receiver is told none of it."],
    "spectrum": ["Received spectrum", "Signal and noise as they reach the receiver."],
    "find/profile": ["Is a frame there?", "How well each moment fits the known pattern that opens every frame. Above the dashed line counts as found. The height also depends on where between two of the receiver's samples the frame happens to start, so it moves from frame to frame."],
    "find/estimates": ["What was found", "The first, coarse answer. Where a second number stands beside it, that is the true value, which the receiver does not know."],
    "follow/profile": ["Phase through the frame", "How far the carrier still turns after the frequency correction, read from known parts of the frame. This is taken out too."],
    "follow/estimates": ["Frequency, step by step", "Three estimates, each made on what the one before left over, beside the true value, which the receiver does not know."],
    "symbols/constellation": ["Data symbols", "Each point carries two bits, by the quarter it falls in; the middles of the four groups are at 0.7 on both axes. Noise spreads the four groups; where they run into each other, bits are wrong."],
    "symbols/estimates": ["Quality", "On the headers, at the start of the frame, and on the data all through it. The two are separate estimates and need not agree exactly. On a very weak signal it reads too high, because a symbol that strays is counted to the group it lands in."],
    "headers/segments": ["Headers", "Two headers say what the frame holds. Each has its own check; without them the data cannot be placed."],
    "headers/estimates": ["What they say", "Read from the headers that passed. In this demo a codeword always carries 1,024 bytes, sent in QPSK, two bits a symbol."],
    "words/segments": ["Codewords", "One box a codeword, numbered as the picture's pieces are. Green: all its checks hold. Amber: some still fail, and the codeword is lost."],
    "words/profile": ["Rounds of correction", "How many rounds each codeword took; a weak signal needs more, up to 20."],
    "words/estimates": ["Error correction", ""],
    "shown/media": ["Picture received", "Put together from the codewords that arrived, grey where one is missing."],
    "shown/estimates": ["Delivered", ""],
    "arrival/timeline": ["Measured shift over the pass", "Each point is the frequency measured on one received frame; the line is the orbit's calculated shift. A receiver clock that is off moves all points up or down together, until the shift is more than the receiver can measure."],
    "arrival/estimates": ["Arrival", "When the frame arrived, as measured, and its shift, against the true values."]}


BY_RTL = {
    "find": "The RTL finds the opening pattern and measures the coarse frequency by itself. The curve is the model's.",
    "follow": "The RTL measured these frequencies itself. To read the data, it was given the start and the frequency that the software model had found. The curve is the model's.",
    "symbols": "The RTL's symbols were not saved, so this block shows the model's.",
    "headers": "Read by the RTL. If a header failed its check, it would stop here.",
    "words": "Corrected by the RTL. At the weak ends of the pass it loses codewords a little earlier than the model, mostly because the hardware design stops its error correction after 8 rounds, where the model on this page allows 20. Choose math to compare.",
    "shown": "Put together from the bytes the RTL gave out, only where the codeword passed and its own check agrees.",
    "arrival": "Arrival and shift as the RTL measured them, against the true values. This demo does not calculate a position."}


RTL_ROUNDS = 8                             # the RTL's limit; the model on this page may take 20
PANELS_RTL = {**PANELS,
    "find/estimates": ["What was found", "Measured by the RTL. The second number is the true value, which the receiver does not know."],
    "follow/estimates": ["Frequency, step by step", "Two estimates by the RTL, the second made on what the first left over, beside the true value, which the receiver does not know."],
    "words/profile": ["Rounds of correction", f"How many rounds each codeword took in the RTL. The hardware design stops after {RTL_ROUNDS}; the model on this page allows 20."],
    "arrival/timeline": ["Measured shift over the pass", "Each point is the frequency the RTL measured on one frame; the line is the orbit's calculated shift."]}


def note(name: str, f: dict) -> str:
    k = f["geometry"]
    if f.get("rtl") is not None and not f["rtl"]["why"] and name in BY_RTL:
        return BY_RTL[name]
    return {
        "picture": f"{CREDIT} {len(f['blob']):,} bytes of JPEG in {len(f['pieces'])} pieces, with a number and a check in each. The other {f['spare']} codewords of the frame are filler.",
        "frame": f"Our own frame, built the way published research describes the Starlink downlink: 240 MHz wide, {FRAME_MS:.2f} ms long. The page computes it at 480 million samples a second, twice the least that such a band needs. Independent work, not affiliated with SpaceX. Source: {PAPER}.",
        "sky": (f"A satellite {k['altitude_km']:.0f} km up moves at {k['speed_kmh']:,.0f} km/h. The channel is centred at {SAT.CARRIER_HZ / 1e9:.3f} GHz. Distance weakens the signal and speed shifts its frequency; "
                "both come from a circular orbit straight overhead. The Earth's rotation and the weather are left out. A step is one frame, and the pass moves on 10 s with each."),
        "find": "The receiver knows neither when a frame starts nor how far its frequency is off. It looks for the known opening pattern.",
        "follow": "The frequency is measured more exactly, then followed through the whole frame.",
        "symbols": f"The channel is measured on a known part of the frame and taken out. A sample of {SYMBOLS:,} of the frame's data symbols is drawn.",
        "headers": "If a header fails its check, the receiver stops here: it does not guess where the data starts.",
        "words": "Each codeword carries 1,024 bytes and is corrected on its own.",
        "shown": "Only bytes whose codeword passed, and whose own check agrees, are used.",
        "arrival": "When the frame arrived and how far its frequency is shifted, as measured, compared with the truth. This demo does not calculate a position."}[name]


def row(name, unit, value, reference=None, shown=None):
    r = {"name": name, "unit": unit, "value": value, "reference": reference, "verdict": "not_judged", "why": "",
         "words": {"verdict": "", **({} if reference is not None else {"reference": "—", "difference": "—"}), **({} if shown is None else {"value": shown})}}
    if reference is not None and value is not None:
        r["difference"] = round(value - reference, 2)
    return r


def curve(altitude_km: float) -> list:
    return [[t, round(SAT.pass_at(altitude_km, t)["doppler_hz"] / 1e3, 2)] for t in range(-SPAN_S, SPAN_S + 1, 5)]


def shift_axis(*values) -> dict:
    top = max(100.0, *(abs(v) for v in values))
    top = math.ceil(top / 100) * 100.0
    return {"min": -top, "max": top, "unit": "kHz", "label": "frequency shift"}


def side(k: dict) -> dict:
    """The pass seen from the side, in km: x along the ground track from the dish, y above its horizon."""
    earth, a = EARTH_M / 1e3, EARTH_M / 1e3 + k["altitude_km"]
    turn = SAT.speed(k["altitude_km"] * 1e3) / (a * 1e3)
    at = lambda r, p: [round(r * math.sin(p), 1), round(r * math.cos(p) - earth, 1)]      # noqa: E731
    span = np.linspace(-SPAN_S * turn, SPAN_S * turn, 49)
    sat = at(a, k["angle"])
    wide = round(a * math.sin(SPAN_S * turn) * 1.08)
    return dict(x={"min": -float(wide), "max": float(wide), "unit": "km"}, y={"min": -round(wide * 0.16, 1), "max": round(k["altitude_km"] * 1.2, 1), "unit": "km"}, equal=True,
                lines=[{"points": [at(earth, p) for p in span * 1.05], "tone": PLAIN, "label": "ground"}, {"points": [at(a, p) for p in span], "tone": OTHER, "label": "orbit", "dash": True},
                       {"points": [[0.0, 0.0], sat], "tone": TRUTH}],
                marks=[{"x": 0.0, "y": 0.0, "label": "dish", "shape": "triangle"}, {"x": sat[0], "y": sat[1], "label": "satellite", "shape": "square", "tone": TRUTH}])


def pieces_of(words: list[dict], count: int) -> list[bytes | None]:
    """The picture's pieces from the codewords that passed, each placed by its own number."""
    got = {}
    for w in words:
        if w["ok"]:
            n = int.from_bytes(w["data"][media.LAB_LEN + 6:media.LAB_LEN + 8], "little")
            read, why = media.app_check(w["data"][:media.OVERHEAD + n])
            if why is None:
                got[read["seq"]] = read["payload"]
    return [got.get(i) for i in range(count)]


def message(view, block, arr=None, **extra):
    """One view message of this run's frame."""
    head = {"block": block, "packet": 0, "basis": "model", "t": 0, **extra}
    if arr is None:
        return view, head, None
    a = np.ascontiguousarray(arr, dtype=np.uint8 if arr.dtype == np.uint8 else np.float32)
    return view, {**head, "dtype": "u8" if a.dtype == np.uint8 else "f32", "shape": list(a.shape)}, a.tobytes()


def nothing(block, why, views):
    for v in views:
        yield message(v, block, withheld=why, absent=True)


def draw_picture(f):
    yield message("media", "picture", np.frombuffer(f["blob"], np.uint8), frame=0, frames=1, cut=[len(p) for p in f["pieces"]], say=CREDIT)


def draw_pass(f):
    k = f["geometry"]
    yield message("plan", "sky", **side(k))
    yield message("timeline", "sky", x=AT, y=shift_axis(*(v for _, v in f["curve"])), lines=[{"points": f["curve"], "tone": PLAIN}], cursor=k["t"],
                  marks=[{"x": k["t"], "y": round(k["doppler_hz"] / 1e3, 2), "tone": TRUTH, "label": "now"}])
    louder = round(-k["loss_db"], 1) + 0.0                            # + 0.0: never a minus zero
    yield message("estimates", "sky", rows=[
        row("satellite", "", None, shown="overhead" if abs(k["t"]) < 0.5 else f"{abs(k['t']):.0f} s {'before' if k['t'] < 0 else 'after'} overhead"),
        row("speed", "km/h", None, shown=f"{k['speed_kmh']:,.0f} km/h"), row("distance", "km", round(k["range_m"] / 1e3)), row("height over the horizon", "°", round(k["elevation"])),
        row("one way", "ms", round(k["range_m"] / LIGHT * 1e3, 2)), row("Doppler shift", "kHz", round(k["doppler_hz"] / 1e3, 1) + 0.0),
        row("signal to noise", "dB", None, shown=f"{f['snr_db']:.1f} dB" if f["on"] else "no signal, noise only"),
        *([row("against 550 km overhead", "dB", None, shown=f"{louder:+.1f} dB, by distance")] if f["on"] else [])])


def draw_received(f, views, acc):
    for view, extra, arr in analyzer.messages(f["channel"]["y"], views, acc):
        yield message(view, "sky", arr, **extra)


def draw_frame(f):
    n = len(f["pieces"])
    yield message("segments", "frame", unit="", said=f"The frame: 2 sync symbols, then {SLOTS - 2} symbols with two headers and the data, 4.4 µs each. Its data: {n} codewords with the picture and {f['spare']} of filler.", rows=[
        {"label": "the first six symbols", "bare": True, "spans": [{"name": "sync symbol, the pattern the receiver looks for", "text": "sync 1", "size": 1}, {"name": "sync symbol, for measuring the channel", "text": "sync 2", "size": 1},
                                                                   {"name": "the first header, then data", "text": "first header, then data", "size": 4, "tone": 2}]},
        {"label": f"the whole frame, {SLOTS} symbols", "bare": True, "spans": [{"name": "sync symbols", "text": "", "size": 2}, {"name": "headers and data", "text": "headers and data", "size": SLOTS - 2, "tone": 2}]},
        {"label": f"its {n + f['spare']} codewords", "bare": True, "spans": [{"name": "with the picture", "text": f"{n} with the picture", "size": n}, {"name": "filler", "text": f"{f['spare']} filler", "size": f["spare"]}]}])


def rtl(f) -> bool:
    """This frame's results are the RTL's, not the model's."""
    return (f["received"]["frame"] or {}).get("by") == "RTL"


def draw_find(f):
    metric, frame, limit = f["received"]["metric"], f["received"]["frame"], f["threshold"]
    group = metric.size // 600                                       # the highest match of each of 600 stretches of time
    cut = metric[:group * 600].reshape(600, -1).max(1)
    top, best = float(max(metric.max(), 4 * limit)), round(float(metric.max()), 3)
    x = {"min": 0.0, "max": round(metric.size / 240e3, 4), "unit": "ms", "label": "time"}
    yield message("profile", "find", x=x, y={"min": 0.0, "max": round(top * 1.1, 3), "unit": "", "label": "match"},
                  lines=[{"points": [[round((i + 0.5) * group / 240e3, 4), round(float(v), 4)] for i, v in enumerate(cut)], "tone": PLAIN, "label": "match"},
                         {"points": [[0.0, limit], [x["max"], limit]], "tone": OTHER, "dash": True, "label": "limit"}],
                  marks=[{"x": round(frame["start"] / 480e3, 4), "y": round(float(metric.max()), 4), "tone": FOUND, "shape": "ring", "label": "frame found"}] if frame else [])
    if rtl(f):
        yield message("estimates", "find", rows=[row("frame", "", None, shown="found by the RTL" if frame["found"] else "not found by the RTL"),
                                                 *([row("frequency, coarse", "kHz", round(frame["coarse_hz"] / 1e3, 2), round(f["channel"]["cfo_hz"] / 1e3, 2))] if frame["found"] else []), *outside(f)])
    elif frame is None:
        yield message("estimates", "find", rows=[row("frame", "", None, shown="none found"), row("highest match", "", best), row("limit", "", limit)])
    else:
        yield message("estimates", "find", rows=[row("frame", "", None, shown="found"), row("match", "", best),
                                                 row("frequency, coarse", "kHz", round(frame["coarse_hz"] / 1e3, 2), round(f["channel"]["cfo_hz"] / 1e3, 2)), *outside(f)])


def outside(f) -> list[dict]:
    """Said where the true shift is beyond what the opening pattern can tell apart."""
    true = f["channel"]["cfo_hz"]
    return [row("why it is wrong", "", None, shown=f"the shift is {abs(true) / 1e3:,.0f} kHz; past {REACH_KHZ:,.0f} kHz the pattern reads as another one")] if abs(true) > REACH_KHZ * 1e3 else []


def draw_follow(f):
    frame, truth = f["received"]["frame"], round(f["channel"]["cfo_hz"])
    turn = np.degrees(frame["phase"] - frame["phase"][0])
    reach = max(10.0, math.ceil(float(np.abs(turn).max()) / 10) * 10.0)
    ms = (np.arange(turn.size) + 2.5) * 2112 / 480e3
    yield message("profile", "follow", x=MS, y={"min": -reach, "max": reach, "unit": "°", "label": "phase left"}, marks=[],
                  lines=[{"points": [[round(float(a), 4), round(float(b), 2)] for a, b in zip(ms[::2], turn[::2])], "tone": FOUND}])
    steps = [("coarse, from the opening pattern", "coarse_hz"), ("refined", "fine_hz"), *([] if rtl(f) else [("after following it through the frame", "final_hz")])]      # the RTL hands out no third figure
    yield message("estimates", "follow", rows=[*(row(name, "Hz", round(frame[k]), truth) for name, k in steps if frame[k] is not None), *outside(f)])


def data_quality(e) -> float:
    """Signal to noise in dB as the data symbols show it: how far they lie from the middles of their groups, 1 = the header's level."""
    data = e[e.size // 60:e.size // 60 * 58]
    middle = (np.sign(data.real) + 1j * np.sign(data.imag)) * 0.5 ** 0.5
    return float(-10 * np.log10(np.mean(np.abs(data - middle) ** 2)))


def draw_symbols(f):
    frame = f["received"]["frame"]
    e = frame["symbols"]
    some = compute.decimate_constellation(e[e.size // 60:e.size // 60 * 58], SYMBOLS)
    outside_of = lambda size: int(np.sum(np.abs(np.asarray(some, np.float32).reshape(-1, 2) * size).max(1) > EDGE))      # noqa: E731
    half = outside_of(1.0) > SYMBOLS // 50                           # the plot's size is fixed: a wide cloud is drawn at half its size
    size = 0.5 if half else 1.0
    out, true = outside_of(size), round(f["snr_db"], 1) if f["on"] else None
    yield message("constellation", "symbols", np.asarray(some, np.float32) * size, label=(
        "Each point carries two bits, by the quarter it falls in. Noise spreads the four groups; where they run into each other, bits are wrong. "
        f"{SYMBOLS:,} of the frame's data symbols" + (f", drawn at half size: the groups' middles are at {0.5 * 0.5 ** 0.5:.2f} on both axes" if half else f"; the groups' middles are at {0.5 ** 0.5:.1f} on both axes")
        + (f"; {out:,} lie outside the plot." if out else ".")))
    data = data_quality(e)
    yield message("estimates", "symbols", rows=[
        row("signal to noise, measured on the headers", "dB", round(frame["snr_db"], 1), true), row("signal to noise, judged on the data", "dB", round(data, 1), true), *outside(f)])


def draw_headers(f):
    ok, words = f["received"]["frame"]["headers"], f["received"]["words"]
    yield message("segments", "headers", unit="", said="Two headers say what the frame holds; without them the data cannot be placed. " + "; ".join(f"header {i + 1}: its check {'holds' if g else 'fails'}" for i, g in enumerate(ok)).capitalize() + ".", rows=[{"label": "headers", "bare": True, "spans": [
        {"name": f"header {i + 1}: check {'holds' if g else 'fails'}", "text": f"header {i + 1} {'holds' if g else 'fails'}", "size": 1, "tone": "ok" if g else "fail"} for i, g in enumerate(ok)]}])
    yield message("estimates", "headers", rows=[row("codewords announced", "", len(words))] if all(ok) else
                  [row("codewords announced", "", None, shown="cannot be read")])


def draw_words(f):
    words, n = f["received"]["words"], len(f["pieces"])
    good, same = sum(w["ok"] for w in words), sum(w["ok"] and w["data"] == f["data"][1024 * i:1024 * (i + 1)] for i, w in enumerate(words))
    boxes = [{"name": f"codeword {i}, {f'piece {i} of the picture' if i < n else 'filler'}: " + ("all checks hold" if w["ok"] else f"{'some' if w['open'] is None else w['open']} checks still fail") + f" after {w['rounds']} round{'s' * (w['rounds'] != 1)}",
              "text": str(i), "size": 1, "tone": "ok" if w["ok"] else "fail"} for i, w in enumerate(words)]
    yield message("segments", "words", unit="", said=f"{good} of {len(words)} codewords recovered, after {sum(w['rounds'] for w in words) / len(words):.2f} rounds of correction on average. Green: all its checks hold. Amber: some still fail, and the codeword is lost. Numbers 0 to {n - 1} carry the picture's pieces, the rest are filler.",
                  rows=[{"label": f"{a} to {min(a + 12, len(boxes)) - 1}", "bare": True, "spans": boxes[a:a + 12]} for a in range(0, len(boxes), 12)])
    yield message("profile", "words", x={"min": -1.0, "max": float(len(words)), "unit": "", "label": "codeword"}, y={"min": 0.0, "max": 21.0, "unit": "", "label": "rounds"}, marks=[],
                  lines=[{"points": [[i, w["rounds"]] for i, w in enumerate(words)], "tone": PLAIN}])
    yield message("estimates", "words", rows=[row("codewords recovered", "", None, shown=f"{good} of {len(words)}"), *([row("of these, equal to what was sent", "", None, shown=f"{same} of {good}")] if good else []),
                                              row("rounds, on average", "", round(sum(w["rounds"] for w in words) / len(words), 2)), row("rounds, at most", "", max(w["rounds"] for w in words))])


def draw_shown(f):
    n, sizes = len(f["pieces"]), [len(p) for p in f["pieces"]]
    parts = pieces_of(f["received"]["words"], n)
    have = sum(p is not None for p in parts)
    drawn = f["blob"] if have == n and b"".join(parts) == f["blob"] else jpeg_repair.repair(parts, sizes)
    blob = drawn or b"".join(p if p is not None else bytes([media.FILL]) * m for p, m in zip(parts, sizes))
    yield message("media", "shown", np.frombuffer(blob, np.uint8), frame=0, frames=1, cut=sizes, fragments=["ok" if p is not None else "lost" for p in parts], partial=have < n, arrived=n,
                  drawable=drawn is not None, say=(          # the page writes "The picture " before it, and calls a piece a block
                      "is whole. " if have == n else f"shows grey where it cannot be drawn: one of its {n} pieces, here called blocks, is missing, or came in but cannot be placed without its neighbours. " if drawn is not None else "cannot be drawn without its first piece. ") + CREDIT)
    yield message("estimates", "shown", rows=[row("pieces of the picture", "", None, shown=f"{have} of {n}"), row("bytes of the picture", "", None, shown=f"{sum(len(p) for p in parts if p):,} of {len(f['blob']):,}"),
                                              row("picture", "", None, shown="whole, every byte as sent" if drawn == f["blob"] else "with gaps" if drawn else "cannot be drawn")])


def draw_arrival(f):
    frame, sent = f["received"]["frame"], f["channel"]
    off = (frame["arrival"] - sent["start"]) / 480e6
    yield message("estimates", "arrival", rows=[row("arrival time, difference from the truth", "ns", round(off * 1e9, 1)), row("the same as a distance", "m", round(off * LIGHT, 2)),
                                                *([row("frequency shift, before following it through the frame" if rtl(f) else "frequency shift", "Hz", round(frame["final_hz"]), round(sent["cfo_hz"]))] if frame["final_hz"] is not None else []),
                                                row("of it, the receiver's own clock", "Hz", None, shown=f"{f['clock_ppm'] * SAT.CARRIER_HZ / 1e6:,.0f} Hz (known here only because it is your setting)"), *outside(f)])


def emit(session, views, acc):
    """The run's messages, each with the name of what computed it; under rtl, a view of the RTL's with no result for this frame says why."""
    asked = session.facts.get("rtl")
    for view, head, body in _emit(session.facts, views, acc):
        if asked is not None and session.facts["received"] is not None and (head["block"], view) in RTL.VIEWS:
            if asked["why"]:                             # also over what stopped the model: the RTL never had this frame
                view, head, body = message(view, head["block"], withheld=asked["why"], absent=True)
            else:
                head["basis"] = "RTL"
        yield view, head, body


def _emit(f, views, acc):
    yield from draw_picture(f)
    yield from draw_pass(f)
    if f["received"] is None:
        yield from nothing("sky", SAT.ABSENT, analyzer.VIEWS)
        for block, shown in f["views"].items():
            if block not in ("picture", "sky"):
                yield from nothing(block, SAT.ABSENT, shown)
        return
    yield from draw_received(f, views, acc)
    yield from draw_frame(f)
    yield from draw_find(f)
    yield message("timeline", "arrival", **track(f, acc))
    if f["received"]["frame"] is None:
        for block in ("follow", "symbols", "headers", "words", "shown"):
            yield from nothing(block, "no frame was found", f["views"][block])
        yield from nothing("arrival", "no frame was found", ["estimates"])
        return
    yield from draw_follow(f)
    yield from draw_symbols(f)
    yield from draw_headers(f)
    yield from draw_arrival(f)
    if all(f["received"]["frame"]["headers"]):
        yield from draw_words(f)
        yield from draw_shown(f)
    else:
        for block in ("words", "shown"):
            yield from nothing(block, "a header failed its check, so the data was not placed", f["views"][block])


def track(f: dict, acc: dict) -> dict:
    """The calculated shift over the pass and what was measured on the frames so far, one point a moment of the pass."""
    seen = acc.setdefault("track", {})
    frame = f["received"]["frame"]
    if frame is not None and frame["final_hz"] is not None:
        seen[f["geometry"]["t"]] = round(frame["final_hz"] / 1e3, 2)
    else:
        seen.pop(f["geometry"]["t"], None)
    for later in [t for t in seen if t > f["geometry"]["t"]]:         # a new pass, or a step back: nothing is known of what comes
        del seen[later]
    every = [v for _, v in f["curve"]]
    return dict(x=AT, y=shift_axis(*every, *seen.values()), cursor=f["geometry"]["t"], lines=[{"points": f["curve"], "tone": TRUTH, "dash": True, "label": "calculated from the orbit"}],
                marks=[{"x": t, "y": v, "tone": FOUND, "shape": "ring"} for t, v in sorted(seen.items())])


DRAWS = {"frame": [draw_frame], "find": [draw_find, outside], "follow": [draw_follow, outside], "symbols": [draw_symbols, data_quality], "headers": [draw_headers], "words": [draw_words], "arrival": [track, draw_arrival]}
