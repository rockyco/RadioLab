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
