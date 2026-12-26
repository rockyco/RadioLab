# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The sweep's knob judgement (ui_audit_exact): a knob is read at its two values twice each, and only a view that repeats
itself at both and differs between them, at or after the knob's block, is its doing."""
import ui_audit_exact as UX
import ui_audit_sweep as UW


def run(view="packets", block="rx", n=6, changed=(), drift=0, more=()):
    """One run's messages: a level a packet, other in the packets of ``changed``; an average that goes on by ``drift``."""
    out = [{"block": block, "view": view, "series": None, "packet": p, "key": (p, p in changed)} for p in range(n)]
    return out + [{"block": block, "view": "average", "series": None, "packet": p, "key": (p, drift)} for p in range(n)] + list(more)


def test_one_packet_that_differs_is_found_wherever_it_lies_in_the_run():
    said, loose = UX.moved(run(), run(changed=(4,)), run(), run(changed=(4,)))
    assert said == "rx.packets: 1 of 6 packet(s) differ" and loose == []


def test_a_run_grown_longer_or_a_view_that_goes_is_a_change():
    assert "2 of 8" in UX.moved(run(), run(n=8), run(), run(n=8))[0]
    gone = [m for m in run() if m["view"] != "packets"]
    assert "rx.packets: 6 of 6" in UX.moved(run(), gone, run(), gone)[0]


def test_a_knob_that_changes_nothing_shows_nothing_whatever_drifts():
    assert UX.moved(run(), run()) == ("", [])                                    # two runs are enough to say so
    assert UX.moved(run(), run(drift=1), run(drift=2), run(drift=3)) == ("", ["rx.average"])


def test_a_view_before_the_knobs_block_proves_nothing():
    up = lambda k: run(more=[{"block": "channel", "view": "spectrum", "series": "out", "packet": 0, "key": k}])   # noqa: E731
    assert UX.moved(up(1), up(2), up(1), up(2), blocks={"rx", "compare"}) == ("", [])
    assert UX.moved(up(1), up(2), up(1), up(2))[0].startswith("channel.spectrum#out")
    assert UX.moved(up(1), up(2), up(1), up(2), views=["packets"]) == ("", [])


def test_two_quick_sweeps_of_one_head_list_the_same_states():
    """The quick sweep takes a knob one step from the value the page holds when it gets there, and looks again at the
    far bound only when the step moved nothing. Two sweeps of one head (the averaging knob met at 2 in one, at 15 in the
    other, which also needed the far look) must list the same states, so a smaller count is less coverage."""
    def labels(loaded, far):
        out = ["views/*=as loaded", UW._state_label("", "views", "averaging", loaded + 1, False)]
        return out + ([out[-1] + UW.FAR] if far else []) + [UW._state_label("", "channel", "seed", 7 * loaded, False)]
    one, two = labels(2, False), labels(15, True)
    assert one != two
    assert UW._states(one) == UW._states(two) == ["channel/seed", "views/*=as loaded", "views/averaging"]


def test_a_full_sweep_keeps_each_choice_its_own_state():
    assert UW._states([UW._state_label("rtl:", "views", "nfft", n, True) for n in (64, 128)]) == \
        ["rtl:views/nfft=128", "rtl:views/nfft=64"]


def live(msgs, sigs, sampled):
    """The liveness verdict's problems on one panel: ``msgs`` as (time, packet, key), ``sigs`` its picture at each look."""
    s, said = object.__new__(UW.Sweep), []
    s.sampled, s.js, s.check = sampled, lambda _: "", lambda label, name, problems, detail="": said.extend(problems)
    ms = [{"t": t, "packet": k, "key": key, "block": "rx", "view": "constellation", "num": {}} for t, k, key in msgs]
    s.liveness("rx/coarse_cfo", [[("rx.constellation", "rx", "constellation", x)] for x in sigs], ms)
    return said


def test_data_drawn_before_the_first_look_is_not_a_missed_redraw():
    # measured 2026-12-23, public tier, coarse CFO off: an empty message, then the same 288 points in every packet
    msgs = [(33066, 5, 4182), (33319, 6, 1351), (33569, 7, 1351), (33816, 8, 1351), (34067, 9, 1351)]
    assert live(msgs, [358] * 4, sampled=33400) == []
    assert live(msgs, [358] * 4, sampled=33100), "the change came after the first look and the picture stayed: a fault"


def test_a_frozen_panel_is_still_named():
    msgs = [(100 * k, k, 7000 + k) for k in range(6)]
    assert "never redrew" in live(msgs, [358] * 4, sampled=150)[0]
    assert live(msgs, [358, 359, 360, 361], sampled=150) == []


def test_the_layout_waits_for_the_packet_table_to_fill():
    import ui_audit_layout as UL
    held = iter([False, False, True])
    assert UL.filled(lambda _: next(held), t=1, step=0.01) is True
    assert UL.filled(lambda _: False, t=0.05, step=0.01) is False      # a table that never fills is measured, not waited for


def stalled(arrived, per_run):
    """The stall the liveness check reports for messages ``arrived`` as (run, packet), a run holding ``per_run`` packets."""
    s, said = object.__new__(UW.Sweep), []
    s.js = lambda expr: per_run if "perRun" in expr else ""
    s.check = lambda label, name, problems, detail="": said.extend(problems)
    s.liveness("rx/snr_db", [[]], [{"t": k, "run": r, "packet": p, "key": k, "block": "rx", "view": v, "num": {}}
                                   for k, (r, p) in enumerate(arrived) for v in ("constellation", "spectrum")])
    return [x for x in said if "stalled" in x]


def test_a_stream_of_one_packet_runs_is_counted_by_its_runs():
    # measured 2026-12-24, starlink_ku: 23 runs in 40 s, each with its one packet 0, were called a stall
    assert stalled([(r, 0) for r in range(5)], per_run=1) == []
    assert stalled([(0, 0)], per_run=1), "paused after its first packet"
    assert stalled([(0, 0)] * 9, per_run=1), "one run's packet sent again and again"


def test_a_stream_of_longer_runs_is_counted_by_its_packets():
    assert stalled([(0, p) for p in range(5)], per_run=8) == []
    assert stalled([(r, 3) for r in range(9)], per_run=8), "the same packet, run after run"
    assert stalled([(0, 0)], per_run=8), "paused after its first packet"


def watched(monkeypatch, arrivals, paints=True, every=10, look=8):
    """The liveness problems of a real window on one plot over a page played by a clock in ms: ``arrivals`` as (time, key),
    painted ``every`` ms after they arrive unless the plot is stuck; a look takes ``look`` ms and sees the page as it began."""
    s, said, clock = object.__new__(UW.Sweep), [], [0.0]
    msg = [{"t": t, "run": i, "packet": 0, "key": k, "block": "sky", "view": "spectrum", "num": {}} for i, (t, k) in enumerate(arrivals)]
    here = lambda t0=0: [m for m in msg if t0 <= m["t"] <= clock[0]]           # noqa: E731

    def js(e):
        now, clock[0] = clock[0], clock[0] + 1
        sig = [["sky.spectrum", "sky", "spectrum", next((m["key"] for m in reversed(msg) if m["t"] + every <= now), 0) if paints else 0]]
        if "sig()" in e:
            clock[0] = now + look
            return [now, sig] if "now()" in e else sig
        if "now()" in e:
            return now
        return {"S.header && S.header.packet_s": 0.25, "__sw.perRun()": 1, "__sw.counters()": {}, "__sw.rewrites()": {}}.get(
            e, len(here()) if e.startswith("new Set(") else bool(here()))
    s.js, s.msgs_since = js, here
    s.check = lambda label, name, problems, detail="": said.extend(problems)
    monkeypatch.setattr(UW.time, "monotonic", lambda: clock[0] / 1000)
    monkeypatch.setattr(UW.time, "sleep", lambda x: clock.__setitem__(0, clock[0] + 1000 * x))
    _, sigs, _, ms = s.window()
    s.liveness("sky/on", sigs, ms)
    return said


def test_a_window_judges_no_plot_on_data_it_did_not_look_at_and_finds_a_stuck_one(monkeypatch):
    """The page repeats a frame four times a second and takes a new one each second. Wherever the window falls, a plot that
    is painted passes and one that is stuck fails (26 Dec: data 1 ms after the last look was held against the plot)."""
    for shift in range(0, 250, 3):
        for phase in range(4):
            arrivals = [(shift + 250 * i, 1 + (i + phase) // 4) for i in range(200)]
            assert watched(monkeypatch, arrivals) == [], (shift, phase)
            assert "never redrew" in watched(monkeypatch, arrivals, paints=False)[0], (shift, phase)
