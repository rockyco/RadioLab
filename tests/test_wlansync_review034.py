# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The independent review of 0.3.4, its sync findings: one test each, every one failing on 6d183ca."""
import os
import queue
import shutil
import subprocess
import threading
from pathlib import Path

import numpy as np
import pytest

from radiolab.demos import wlansync_judge as J
from radiolab.demos import wlansync_model as M
from radiolab.demos import wlansync_public as P
from radiolab.demos import wlansync_views as WV
from radiolab.flow.live import plain_label
from radiolab.views import protocol

WEB = Path(__file__).resolve().parent.parent / "web"
RECORD = os.environ.get(J.ENV)
GALLERY = next((p for n in ("gallery.json", "rtl-gallery.json") if RECORD and (p := Path(RECORD).parent / n).is_file()), None)
data = pytest.mark.skipif(not (GALLERY and os.environ.get(M.ENV)),
                          reason="needs a WLAN_Sync clone and the sweep record with the recorded RTL runs beside it")
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")


@pytest.fixture
def live(tmp_path):
    return P.recorded_live(tmp_path, GALLERY, os.environ[M.ENV], RECORD)


def under(live, backend):        # as the page switches it: a new stream names the backend
    list(live.factory(backend))
    assert live.session.backends["sync"] == backend


def put(live, block, param, value):
    assert live.control({"cmd": "set", "block": block, "param": param, "value": value})["state"] != "refused"


def rows(live):
    return [(h, a) for v, h, a in live.emit(live.session, {}, {}) if v == "estimates" and h["block"] == "judge"]


@data
def test_1_only_the_positions_whose_packet_ends_in_the_window_say_whole(live):
    said = live._bands()
    assert "0..500: the whole packet is inside" in said and "501..2950: the window cuts off" in said


@data
def test_2_the_rtl_judge_is_badged_by_what_its_rows_are(live):
    under(live, "rtl")
    h, _ = rows(live)[0]
    assert h["bases"] == ["RTL", "model"] and h["basis"] == "RTL" and {r["basis"] for r in h["rows"]} == {"RTL", "model"}
    assert all((r["basis"] == "model") == ("(model vs" in r["name"]) for r in h["rows"])


@data
@pytest.mark.parametrize("backend", ("math", "rtl"))
def test_2_every_message_of_a_run_passes_the_wire(live, backend):
    """A basis the protocol does not know ended the stream at the judge's first message: under rtl no packet was judged."""
    for snr in (20.0, 21.0, 3.0):
        put(live, "channel", "snr_db", snr)
        sent = [protocol.peek(protocol.encode(*m)) for m in live.factory(backend)]
        assert any(h.get("block") == "judge" for h in sent)


@data
def test_3_each_stage_shows_its_own_functions_or_says_why_not(live):
    ask = lambda s: live.api("GET", "/api/source", {"block": ["sync"], "stage": [s]})[1]      # noqa: E731
    names = [tuple(p["name"] for p in ask(s)["parts"]) for s in WV.STAGE_CODE]
    assert len(set(names)) == 4 and all(names)
    under(live, "rtl")
    want = {"prefilter": ["sync_prefilter"], "detect": ["sync_metric", "sync_detect"],
            "estimate": ["sync_estimate", "cordic_angle", "nco_rotate"], "output": ["sync_output", "nco_rotate"]}
    for s, functions in want.items():
        got = ask(s)
        assert [p["name"] for p in got["parts"]] == functions and "HLS C++" in got["whose"]
        for p in got["parts"]:
            lines = (Path(os.environ[M.ENV]) / p["file"]).read_text().splitlines(keepends=True)
            assert p["code"] == "".join(lines[p["start"] - 1:p["end"]]) and p["code"].endswith("}\n")
            assert f" {p['name']}(" in p["code"] and p["code"].count("{") == p["code"].count("}")


def test_3_a_checkout_without_the_stages_cpp_says_so(tmp_path):
    got = WV.listing("sync", "rtl", object(), None, tmp_path, "detect")
    assert got["parts"] == [] and "not in this WLAN_Sync checkout" in got["note"]


@data
def test_4_5_6_the_stage_views_say_and_draw_their_own_work(live):
    est = live.stage_view(0, "estimate")["views"][0]["note"]
    assert "x = 192 is its first sample" in est and "at x = 224" in est
    det = live.stage_view(0, "detect")["views"][0]["marks"]
    assert det["threshold"] == live.l0.DETECT_THRESHOLD and det["markers"][0]["at"] == live._cap(0)["start"]
    pre = live.stage_view(0, "prefilter")["views"][0]
    a, b, h = (np.array(k["data"]) for k in pre["lines"])
    stop = h < -40
    assert pre["kind"] == "lines" and stop.any() and np.all(b[stop] < a[stop] - 10)


@data
def test_7_8_the_tones_caption_and_axes_follow_the_points(live):
    def tones(block):
        return [(h, np.frombuffer(a, np.float32)) for v, h, a in live.emit(live.session, {}, {})
                if v == "constellation" and h["block"] == block]
    assert all("both symbols fall on one pair" in h["caption"] for h, _ in tones("sync"))
    put(live, "channel", "snr_db", 3.0)
    assert all("no clean pair" in h["caption"] for h, _ in tones("sync"))
    for block in ("channel", "sync"):
        assert all(np.abs(a).max() <= h["extent"] for h, a in tones(block))


@data
def test_12_17_a_nearest_recorded_setting_runs_and_the_notes_apply(live):
    under(live, "rtl")
    put(live, "channel", "snr_db", 21.0)
    h = {}
    h["backends"] = {}
    live.header_extra(h, "rtl")
    near = h["nearest"][0]
    status, got = live.apply_preset(near["name"])
    assert status == 200 and got["backend"] == "rtl" and live.session.rtl["state"] == "ok"
    assert near["name"] not in live.presets() and P.PublicSync.RELEASE_NOTES == "radiolab"


def test_11_a_simulated_rtl_is_never_called_an_fpga_build():
    assert "FPGA" not in plain_label("RTL: build72d", "rtl")[0] and "FPGA" in plain_label("build72d", "board")[0]


@needs_node
def test_9_a_marker_outside_the_zoom_draws_no_label():
    js = """const vm=require("vm"),fs=require("fs");const said=[];
const g=new Proxy({font:"10px x",measureText:(t)=>({width:6*String(t).length}),fillText:(t)=>said.push(t)},{get:(o,k)=>k in o?o[k]:()=>{},set:()=>true});
const c={console,getComputedStyle:()=>({getPropertyValue:()=>""}),devicePixelRatio:1,document:{documentElement:{style:{setProperty(){}}},createElement:()=>({})}};
c.window=c;vm.createContext(c);for(const f of ["matlab_colors.js","plots.js"])vm.runInContext(fs.readFileSync(process.argv[1]+"/"+f,"utf8"),c);
const cv={getContext:()=>g,clientWidth:400,clientHeight:150,getBoundingClientRect:()=>({width:400,height:150}),style:{},dataset:{}};g.canvas=cv;
for(const x0 of [0,0.5]){said.length=0;vm.runInContext("Plots",c).line(cv,[{data:Array(100).fill(1),color:"#000"}],null,["",""],{view:{x0,x1:1,y0:0,y1:1},marks:{markers:[{i:5,label:"trig"}]}});console.log(said.includes("trig"));}"""
    r = subprocess.run(["node", "-e", js, str(WEB)], capture_output=True, text=True)
    assert r.stdout.split() == ["true", "false"], r.stderr[-600:]


@data
def test_11_a_stage_that_shows_rtl_data_is_marked_with_it(live):
    assert live.minis(0)["made"] == {}
    under(live, "rtl")
    made = live.minis(0)["made"]
    for s in WV.STAGE_CODE:
        assert set(made.get(s, ["model"])) == set(live.stage_view(0, s)["bases"]), s


@needs_node
def test_14_the_session_header_names_the_public_top_rate_and_the_page_ends_its_list_there():
    from radiolab.views import server

    class Conn:
        commands, closed, sent = queue.Queue(), threading.Event(), []

        def send_binary(self, data):
            self.sent.append(protocol.peek(data))

        def close(self, *a):
            pass
    msg = (protocol.SESSION, {"backend": "math", "graph": {"blocks": [], "edges": []}, "backends": {}, "label": "x"}, None)
    for top, want in ((server.PUBLIC_RATE_MAX, server.PUBLIC_RATE_MAX), (server.RATE_MAX, None)):
        Conn.sent.clear()
        server.stream(Conn(), [msg], 1.0, top=top)
        assert Conn.sent[0].get("top_rate") == want
    js = (WEB / "app.js").read_text()
    fn = js[js.index("function topSpeed"):js.index("function select(name)")]
    run = """const list=(v,sel)=>{const s={options:v.map((x)=>({value:x})),value:sel,add(o){this.options.push(o)}};
s.options.forEach((o)=>{o.remove=()=>s.options.splice(s.options.indexOf(o),1)});return s};let s;const $=()=>s;function Option(t,v){this.value=v}
""" + fn + """for(const sel of ["16","1"]){s=list(["1","4","16"],sel);topSpeed(8);topSpeed(8);console.log(s.options.map((o)=>o.value).join(),s.value)}"""
    r = subprocess.run(["node", "-e", run], capture_output=True, text=True)
    assert r.stdout.split() == ["1,4,8", "8", "1,4,8", "1"], r.stderr[-600:]


def test_10_16_a_finger_has_its_size_and_the_way_back_covers_nothing_on_a_phone():
    css, js = (WEB / "style.css").read_text(), (WEB / "app.js").read_text()
    coarse = css[css.index("@media (pointer: coarse)"):][:400]
    assert all(c in coarse for c in (".in-actions button", ".node .open", ".node .edit-toggle", "min-height: 32px"))
    phone = css[css.index(".insp-back { position: fixed"):]
    assert ".insp-back { position: static" in phone[:500] and "el.before(b)" in js
    assert "rect.hit" in css and "32 / view.k" in (WEB / "subgraph.js").read_text()
