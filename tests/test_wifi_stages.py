# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The RX stage knobs: settings of the public model's own stages, tuned under math only; at the defaults the
receiver is the exported model untouched, and every substitute is restored after its call."""
import json
from types import SimpleNamespace

import numpy as np
import pytest

from radiolab.demos import wifi_knobs as K
from radiolab.demos import wifi_stages as WS
from radiolab.demos.wifi_live import Live

pytestmark = pytest.mark.private
rm, rx_public = WS.rm, WS.rx_public


@pytest.fixture(scope="module")
def live(tmp_path_factory):
    return Live(tmp_path_factory.mktemp("stages"), {"tx": {"packets": 3}})


def _x(live, i=0):
    return np.asarray(live.session._outputs["channel.out"][i].data, np.complex128)


def test_defaults_are_read_from_the_model_and_leave_it_untouched(live):
    assert WS.DEFAULTS["cp_backoff"] == rm.BACKOFF and WS.DEFAULTS["detect_threshold"] == 0.5
    assert {k["stage"] for k in WS.KNOBS} == {"detect", "cfo", "ofdm", "eq/pilot"}   # none on the described-only six
    x = _x(live)
    a, b = rx_public.receive(x), WS.receive(x, stages=dict(WS.DEFAULTS))
    assert np.array_equal(a["psdu"], b["psdu"]) and np.array_equal(a["eq_data"], b["eq_data"])


def test_a_setting_changes_the_decode_and_is_restored_after_the_call(live):
    before = {n: getattr(rm, n) for n in ("packet_detect", "coarse_cfo", "fine_cfo", "BACKOFF", "pilot_track")}
    x = _x(live)
    base = WS.receive(x)
    for stages in ({"cp_backoff": 0}, {"pilot_tracking": False}, {"coarse_cfo": False, "fine_cfo": False}):
        got = WS.receive(x, stages=stages)
        assert not np.array_equal(got["eq_data"], base["eq_data"]), stages
    assert WS.receive(x, stages={"coarse_cfo": False, "fine_cfo": False})["coarse_cfo_hz"] == 0.0
    assert {n: getattr(rm, n) for n in before} == before                     # nothing left substituted
    with pytest.raises(KeyError, match="no RX-PHY stage knob"):
        WS.receive(x, stages={"ldpc_iterations": 3})


def test_coarse_cfo_off_fails_past_the_fine_estimators_range(tmp_path):
    lv = Live(tmp_path, {"tx": {"packets": 2}, "channel": {"cfo_hz": 200e3}})
    ok = lambda: sum(r["status"] == "equal" for r in lv.session.run["per_packet"])  # noqa: E731
    assert ok() == 2
    assert lv.control({"cmd": "set", "block": "rx", "param": "coarse_cfo", "value": False})["state"] == "ready"
    assert ok() == 0                                  # 200 kHz is past the lag-64 estimator's +/-156 kHz


def test_the_spec_greys_the_stage_knobs_outside_math_and_validates_them(live):
    spec = live.knobs("math")["rx"]
    stage = [k for k in spec if k.get("stage")]
    assert [k["name"] for k in stage] == [k["name"] for k in WS.KNOBS] and not any(k.get("locked") for k in stage)
    assert all(k["locked"] == K.RTL_FIXED for k in K.spec({**live.values, "rx": {"backend": "rtl"}}, ["math", "rtl"])["rx"][1:])
    assert all(k["locked"] == K.RECORDED for k in live.knobs("board")["rx"][1:])
    assert K.validate(spec, "pilot_tracking", "false") is False and K.validate(spec, "fine_cfo", True) is True
    for param, value, why in (("pilot_tracking", "maybe", "on or off"), ("cp_backoff", 17, "out of range"),
                              ("detect_threshold", 0.1, "out of range")):
        with pytest.raises(ValueError, match=why):
            K.validate(spec, param, value)


def test_a_stage_knob_reruns_rx_and_compare_only_and_the_rtl_side_runs_at_the_defaults(tmp_path):
    lv = Live(tmp_path, {"tx": {"packets": 2}})
    r = lv.control({"cmd": "set", "block": "rx", "param": "cp_backoff", "value": 8})
    assert r["state"] == "ready" and "re-ran RX-PHY, Compare, MAC RX; cached Source, MAC TX, TX-PHY (802.11 a/n/ac), Channel" in r["message"]
    assert lv.stages()["cp_backoff"] == 8
    assert lv.session._by_name["rx"].params["cp_backoff"] == 8
    lv.values["rx"]["backend"] = "rtl"                # the model beside the RTL is the RTL's receiver: the defaults
    assert lv.stages() == WS.DEFAULTS
    lv.values["rx"]["backend"] = "math"
    lv.inside._taps(0)                                # the stage views are computed at the run's own stage knobs
    assert any(json.loads(k[2]) == lv.stages() for k in lv.inside._model)
