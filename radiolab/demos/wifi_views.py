# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The per-block views of the Wi-Fi graph, from a processed session (the math, rtl and board paths alike).

    tx       envelope |x| with the PPDU's fields marked, output spectrum, payload bytes (hex, first BYTES)
    channel  input and output spectra overlaid (series in / out), the output's waterfall
    rx       L-STF autocorrelation and L-LTF cross-correlation, equalised constellation, the receiver's estimates
    compare  the packet row, and the sent / decoded bytes around the first difference
    source, mac, mac_rx   their glances (wifi_glance): the octets a packet carries, the PSDU's segments, the
             verdict tiles; a chain's slot component (a channel impairment) its output's spectrum
    media    under an image or a video (wifi_media): the frame as sent (source); the same frame cut into its
             fragments, one MPDU each, a cell per fragment by its bytes and labelled sequence/fragment number (mac);
             the frame as rebuilt, each fragment arrived or lost (filled with 0x80) (compare, mac_rx)

Everything computed here is basis ``model``; the packet row and the compare bytes carry the basis of the bytes
they judge (``RTL`` or ``board`` when a backend returned them); a ``NO_RX`` row (no receiver model installed) is
not streamed. The field boundaries are the standard's field durations (``LSIG_START``, ``SIG2_START``,
``LTF2_START``, ...; the tests hold them equal to the receiver model's offsets where that model is installed); the
data field runs to the PPDU's end.
"""
from __future__ import annotations

import numpy as np

from ..views import compute
from . import wifi_glance as G
from . import wifi_media as M
from .wifi import NO_RX

BYTES = 64
WATERFALL_ROWS = 8
ESTIMATES_NOTE = "The math receiver's own outputs for the latest packet."   # the estimates panel's wording, by message
# the PPDU field boundaries at 20 MS/s (20 samples per us), from the standard's field durations (IEEE 802.11-2020
# Table 19-6, 21-5): L-STF 8 us, L-LTF 8, L-SIG 4; HT-SIG 8, HT-STF 4, HT-LTF 4; VHT-SIG-A 8, VHT-STF 4, VHT-LTF 4,
# VHT-SIG-B 4
_US = 20
SYM = 4 * _US
LSTF_LEN, LSIG_START, SIG2_START = 8 * _US, 16 * _US, 20 * _US
DATA_START = SIG2_START
LTF2_START = SIG2_START + 12 * _US
HT_DATA_START = SIGB_START = LTF2_START + 4 * _US
VHT_DATA_START = SIGB_START + 4 * _US
# the legacy training fields' structure (IEEE 802.11-2020 19.3.9.3.3-4): the L-STF ten repetitions of 0.8 us, the
# L-LTF a 1.6 us guard then two 3.2 us symbols (an OFDM symbol, SYM, less its 0.8 us guard)
STF_PERIOD = LSTF_LEN // 10
LTF_GI2 = (LSIG_START - LSTF_LEN) - 2 * (SYM - SYM // 5)


def fields(cfg: dict, ppdu_len: int) -> list[dict]:
    """The PPDU's fields as [{name, start, end}] in samples from the PPDU's first sample."""
    stf2 = LTF2_START - SYM
    common = [("L-STF", 0, LSTF_LEN), ("L-LTF", LSTF_LEN, LSIG_START), ("L-SIG", LSIG_START, SIG2_START)]
    shape = {"L-STF": {"period": STF_PERIOD}, "L-LTF": {"period": SYM - SYM // 5, "guard": LTF_GI2}}
    if cfg["format"] == "HT-MF":
        rest = [("HT-SIG", SIG2_START, stf2), ("HT-STF", stf2, LTF2_START), ("HT-LTF", LTF2_START,
                                                                                  HT_DATA_START),
                ("Data", HT_DATA_START, ppdu_len)]
    elif cfg["format"] == "VHT":
        rest = [("VHT-SIG-A", SIG2_START, stf2), ("VHT-STF", stf2, LTF2_START),
                ("VHT-LTF", LTF2_START, SIGB_START), ("VHT-SIG-B", SIGB_START, VHT_DATA_START),
                ("Data", VHT_DATA_START, ppdu_len)]
    else:
        rest = [("Data", DATA_START, ppdu_len)]
    return [{"name": n, "start": int(a), "end": int(b), **shape.get(n, {})} for n, a, b in common + rest]


def _frames(session, ep: str) -> dict:
    out: dict = {}
    for f in session._outputs.get(ep, []):
        out.setdefault(f.meta["packet"], []).append(f)
    return out


def trace_of(views: dict) -> compute.SpectrumTrace:
    """A spectrum trace at the view knobs: the averaging count, the method and its forgetting factor."""
    return compute.SpectrumTrace(int(views["averaging"]), views.get("average", "running"),
                                 float(views.get("forgetting", 0.9)))


def view_state(state: dict, views: dict) -> dict:
    """The views' accumulators, kept in ``state`` across the stream's runs (the spectrum traces and their holds, the
    waterfall averager, the persistence counts, the constellation density): a viewer sees them build up over the
    loops, and the owner (wifi_live.Live) starts a new ``state`` when a setting changes."""
    if not state:
        state.update(hist={k: trace_of(views) for k in ("tx", "in", "out")},
                     wf=compute.SpectrumTrace(int(views.get("wf_averaging", 1))), pers=compute.Persistence(),
                     dens=compute.Density())
    return state


REBUILT_SAYS = ("as rebuilt from the MPDUs that arrived: a green cell a fragment in, a grey one lost (its octets "
                "0x80), a pale one not yet in; a cell per MPDU, labelled sequence/fragment number.")


def cells_of(re_, order: list[bytes], k: int) -> tuple[list[int], list[int]]:
    """Frame ``k``'s cells (its MPDUs as sent): each one's 802.11 sequence number and fragment number."""
    ps = [M.parse(order[j]) for j in re_.packets(k)]
    return [p["seq"] for p in ps], [p["frag"] for p in ps]


def cut_says(octets: int, seqs: list[int]) -> str:
    """The MAC TX caption of one frame's cut: its MSDUs (one sequence number each) and the MPDUs they go in."""
    sn = list(dict.fromkeys(seqs))
    nums = f"sequence number {sn[0]}" if len(sn) == 1 else f"sequence numbers {sn[0]} to {sn[-1]}"
    return (f"{octets} B of JPEG behind the lab app header (FRAME) in {len(sn)} image-link MSDU(s), {nums}, sent in "
            f"{len(seqs)} MPDU(s) (an MSDU over the threshold in 802.11 fragments); a cell per MPDU, its width the "
            "JPEG octets it carries, labelled sequence/fragment number.")


def messages(session, gap: int, views: dict, state: dict | None = None, media: bool | None = None,
             channel: str | None = "channel", present: set | None = None, withheld: set = frozenset(),
             slots: tuple = (), absent: str = "the receiver did not run here"):
    """(view, header, body) per packet, every block in graph order; ``views`` the FFT size, averaging. ``media``: the
    source sends an image or a video (its frames shown as sent on the source, cut into MPDUs on mac, as rebuilt on
    compare and mac_rx); None decides
    by whether every sent PSDU parses as a fragment. ``channel``: the block the channel's views are drawn on (its
    ``out`` against tx.samples; None: no channel views); ``present``: the graph's blocks (None: every block named
    here), a media view only on those (the run's last frame then said done on compare when mac_rx is left out).
    ``withheld``: the blocks whose own views need a model absent here (the profile's ``noted``): rx then shows the
    envelope at its input, compare the payload sent; ``slots``: the slot components shown by their output's spectrum;
    ``absent``: why a packet was not decoded here (its MAC RX tile)."""
    nfft, mode = int(views["nfft"]), views.get("trace", "normal")
    out_ep = f"{channel}.out" if channel else None
    eps = {k: _frames(session, k) for k in ("tx.samples", "tx.payload", "rx.constellation", "rx.correlation",
                                            "rx.bytes", "compare.result")}
    eps["channel.out"] = _frames(session, out_ep) if out_ep else {}
    slot_eps = {name: _frames(session, f"{name}.out") for name in slots}
    has = (lambda b: True) if present is None else present.__contains__
    st = view_state(state if state is not None else {}, views)
    hist, wf, pers, dens = st["hist"], st["wf"], st["pers"], st["dens"]
    density = views.get("constellation", "points") == "density"
    # an image/video source (wifi_media): every sent MPDU parses; the received frames fill in packet by packet
    sent = {i: bytes(np.asarray(fs[0].data, np.uint8)) for i, fs in eps["tx.payload"].items() if fs}
    framed = bool(sent) and all(M.parse(b) is not None for b in sent.values())   # MPDUs: a MAC header, so an Ack
    shows = media if media is not None else framed
    media = sent_frames = None
    if sent and shows:
        order = [sent[i] for i in sorted(sent)]
        media, sent_frames = M.Reassembly(order), M.Reassembly(order)
        for b in order:
            sent_frames.add(b, b)
    frags = G.fragment_sizes(list(sent.values())) if has("mac") else {}
    shown = set()
    for i in sorted(session._starts):
        t = session._starts[i]

        def msg(view, block, arr, basis="model", **extra):
            arr = np.ascontiguousarray(arr)
            dtype = "u8" if arr.dtype == np.uint8 else "f32"
            arr = arr if dtype == "u8" else arr.astype(np.float32)
            return view, {"block": block, "packet": i, "basis": basis, "t": t, "dtype": dtype,
                          "shape": list(arr.shape), **extra}, arr.tobytes()
        tx = eps["tx.samples"].get(i, [None])[0]
        if tx is not None:
            x, pad = np.asarray(tx.data), int(gap) // 2
            fl = [{**f, "start": f["start"] + pad, "end": f["end"] + pad} for f in fields(tx.meta["cfg"], x.size - 2 * pad)]
            env, red = compute.envelope(x, fields=fl)
            yield msg("envelope", "tx", env, **red, fields=fl, label=tx.meta.get("label", ""))
            tr = hist["tx"].add(compute.spectrum(x[pad:x.size - pad], nfft))
            for series, arr in compute.trace_series(tr, "out", mode):
                yield msg("spectrum", "tx", arr, series=series)
        pay = eps["tx.payload"].get(i, [None])[0]
        if pay is not None:
            yield msg("bytes", "tx", np.asarray(pay.data, np.uint8)[:BYTES], offset=0, n_bytes=int(pay.data.size))
            psdu = bytes(np.asarray(pay.data, np.uint8))
            octets = G.carried(psdu, has("mac"))
            if has("source"):
                yield msg("raster", "source", G.raster(octets), n_bytes=len(octets))
            if has("mac"):
                yield "segments", {"block": "mac", "packet": i, "basis": "model", "t": t, "unit": "B",
                                   "rows": G.segments(psdu, frags)}, None
        if media is not None and i in sent and sent_frames.frame_of(sent[i]) not in shown:
            k = sent_frames.frame_of(sent[i])
            shown.add(k)
            blob, _ = sent_frames.frame(k)
            frame = np.frombuffer(blob, np.uint8)
            yield msg("media", "source", frame, frame=k, frames=len(sent_frames.layout),
                      say=f"as sent, {frame.size} B of JPEG.")
            # the MAC's cut of the frame: its image_link fragments, one MSDU (one sequence number) each, an MSDU
            # longer than the threshold in 802.11 fragments, one MPDU each; a cell an MPDU, labelled as it is sent
            if has("mac"):
                seqs, fragno = cells_of(sent_frames, order, k)
                yield msg("media", "mac", frame, frame=k, frames=len(sent_frames.layout), seqs=seqs, frags=fragno,
                          cut=sent_frames.layout[k], mpdu=len(sent[i]), say=cut_says(frame.size, seqs))
        out = eps["channel.out"].get(i, [None])[0]
        if out is not None and tx is not None:
            for name, v in (("in", tx.data), ("out", out.data)):
                tr = hist[name].add(compute.spectrum(v, nfft))
                for series, arr in compute.trace_series(tr, name, mode if name == "out" else "normal"):
                    yield msg("spectrum", channel, arr, series=series)
            rows = compute.waterfall_rows(out.data, nfft, WATERFALL_ROWS)
            yield msg("waterfall", channel, np.stack([wf.add(r)["avg"] for r in rows]))
            yield msg("persistence", channel, compute.to_u8(pers.add(rows)), lo=pers.lo, hi=pers.hi, spectra=pers.n)
        if "rx" in withheld and tx is not None:    # what reaches the receiver, the fields where the TX put them
            env, red = compute.envelope(np.asarray((out if out is not None else tx).data), fields=fl)
            yield msg("envelope", "rx", env, **red, fields=fl, label="at the receiver's input")
        for name in slots:
            f = slot_eps[name].get(i, [None])[0]
            if f is not None:
                tr = st.setdefault("slots", {}).setdefault(name, trace_of(views))
                for series, arr in compute.trace_series(tr.add(compute.spectrum(np.asarray(f.data), nfft)), "out", mode):
                    yield msg("spectrum", name, arr, series=series)
        for f in eps["rx.correlation"].get(i, []):
            yield msg("correlation", "rx", f.data, series=f.meta.get("series", "metric"))
        for f in eps["rx.constellation"].get(i, []):
            if density:
                v, few = dens.add(f.data), dens.scatter()
                if few is not None:    # too few symbols for a histogram yet: every one of them, as points
                    yield msg("constellation", "rx", few, symbols=dens.symbols)
                else:
                    yield msg("constellation", "rx", compute.to_u8(v), grid=dens.grid, limit=dens.limit,
                              symbols=dens.symbols)
            else:
                yield msg("constellation", "rx", compute.decimate_constellation(f.data))
            yield "estimates", {"block": "rx", "packet": i, "basis": "model", "t": t,
                                "estimates": f.meta.get("estimates", {}), "note": ESTIMATES_NOTE}, None
        for f in eps["compare.result"].get(i, []):
            row = f.meta["row"]
            rx = eps["rx.bytes"].get(i, [None])[0]
            got = None if rx is None or not rx.data.size else bytes(np.asarray(rx.data, np.uint8))
            held = None if rx is None or got is not None else rx.meta.get("withheld")   # this backend gives no bytes
            if has("mac_rx"):
                yield "tiles", {"block": "mac_rx", "packet": i, "basis": row.get("basis", f.meta["basis"]), "t": t,
                                "tile": G.verdict(row, got, has("mac") and framed, absent, held)}, None
            if row["status"] == NO_RX:          # no receiver here: no row; compare shows the payload sent
                if "compare" in withheld and pay is not None:
                    yield msg("bytes", "compare", np.asarray(pay.data, np.uint8)[None, :BYTES], offset=0,
                              n_bytes=int(pay.data.size))
                continue
            yield "packets", {"block": "compare", "packet": i, "basis": row.get("basis", f.meta["basis"]), "t": t,
                              "row": row}, None
            if held:
                yield "bytes", {"block": "compare", "packet": i, "basis": row.get("basis", f.meta["basis"]), "t": t,
                                "withheld": held}, None
            elif pay is not None and (got is not None or row["status"] == "missed"):   # RTL too, where it sent bytes
                off, rows = compute.byte_window(bytes(np.asarray(pay.data, np.uint8)), got, row.get("first_diff"))
                yield msg("bytes", "compare", rows, row.get("basis", "model"), offset=off, n_bytes=row["n_bytes"],
                          first_diff=row.get("first_diff"))
            if media is not None and i in sent:
                k = media.add(sent[i], got)
                blob, states = media.frame(k)
                seqs, fragno = cells_of(media, order, k)
                done = {"done": True} if i == max(sent) else {}   # the run's last packet: a live camera sends its next
                ends = (("compare", {}), ("mac_rx", done)) if has("mac_rx") else (("compare", done),)
                for block, last in ends:   # one live-camera trigger a run: mac_rx's
                    yield msg("media", block, np.frombuffer(blob, np.uint8), row.get("basis", "model"), frame=k,
                              frames=len(media.layout), fragments=states, arrived=media.arrived(k), seqs=seqs,
                              frags=fragno, cut=media.layout[k], say=REBUILT_SAYS, **last)
