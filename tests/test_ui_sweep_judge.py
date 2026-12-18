# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The sweep's knob judgement (ui_audit_sweep._spread_moved) on windows measured from the page: a settled average is
judged on its numbers, a count that only grows is not, and a knob that changed nothing never passes."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ui_audit_sweep as UW  # noqa: E402

# tx.spectrum under views/averaging, measured 2026-12-15 in the public audit's state (averaging 2 -> 16, running):
# the frame-to-frame change falls 2.28 -> 0.23 while the 16-packet mean slides one way for five packets.
BEFORE = {"body.delta": [2.617, 1.613, 2.581, 1.476, 3.129], "body.mean": [-22.522, -22.123, -22.689, -22.676, -23.211]}
AFTER = {"body.delta": [0.305, 0.204, 0.181, 0.314, 0.157], "body.mean": [-22.079, -22.036, -22.008, -21.974, -21.953]}


def window(cols, t0=0):
    n = len(next(iter(cols.values())))
    return [{"block": "tx", "view": "spectrum", "str": {}, "t": t0 + i, "packet": i,
             "num": {p: xs[i] for p, xs in cols.items()}} for i in range(n)]


def test_a_settled_average_sliding_one_way_is_judged_on_its_numbers():
    moved = UW._spread_moved(window(BEFORE), window(AFTER, 10), views=["spectrum"], settled={"spectrum"})
    assert moved.startswith("tx.spectrum body.delta")


def test_without_a_declared_average_a_one_way_view_is_taken_as_a_count():
    assert UW._spread_moved(window(BEFORE), window(AFTER, 10), views=["spectrum"]) == ""


def test_a_settled_average_that_did_not_change_never_passes():
    same = {"body.delta": BEFORE["body.delta"][::-1], "body.mean": AFTER["body.mean"]}
    assert UW._spread_moved(window(BEFORE), window(same, 10), views=["spectrum"], settled={"spectrum"}) == ""


def two_series(out_mean, t0=0):
    """channel.spectrum as the page receives it: series in and out alternating a packet (review 2026-12-15, finding 6)."""
    ms = []
    for i, m in enumerate(out_mean):
        for s, level in (("in", -20.0 + 0.05 * (i % 2)), ("out", m)):
            ms.append({"block": "channel", "view": "spectrum", "series": s, "str": {"series": s}, "t": t0 + i,
                       "packet": i, "num": {"body.mean": level}})
    return ms


OUT_BEFORE, OUT_AFTER = [-40.1, -39.9, -40.2, -39.8, -40.0], [-38.0, -38.1, -37.9, -38.05, -37.95]


def test_a_view_of_two_series_is_judged_per_series():
    moved = UW._spread_moved(two_series(OUT_BEFORE), two_series(OUT_AFTER, 10), views=["spectrum"], settled={"spectrum"})
    assert moved.startswith("channel.spectrum#out body.mean"), moved


def test_two_series_that_did_not_change_never_pass():   # the planted not-applied setting
    assert UW._spread_moved(two_series(OUT_BEFORE), two_series(OUT_BEFORE[::-1], 10), views=["spectrum"],
                            settled={"spectrum"}) == ""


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
