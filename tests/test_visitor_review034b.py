# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The last visitor review of 0.3.4: one test for each repair, every one failing on e109119."""
import os
import re
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

from radiolab.demos import wlansync_judge as J
from radiolab.demos import wlansync_model as M
from radiolab.demos import wlansync_public as P
from radiolab.demos import wlansync_views as WV

WEB = Path(__file__).resolve().parent.parent / "web"
RECORD = os.environ.get(J.ENV)
GALLERY = next((p for n in ("gallery.json", "rtl-gallery.json") if RECORD and (p := Path(RECORD).parent / n).is_file()), None)
data = pytest.mark.skipif(not (GALLERY and os.environ.get(M.ENV)),
                          reason="needs a WLAN_Sync clone and the sweep record with the recorded RTL runs beside it")
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")


@pytest.fixture
def live(tmp_path):
    return P.recorded_live(tmp_path, GALLERY, os.environ[M.ENV], RECORD)


def put(live, block, param, value):
    assert live.control({"cmd": "set", "block": block, "param": param, "value": value})["state"] != "refused"


def views(live, view, block):
    return [h for v, h, _ in live.emit(live.session, {}, {}) if v == view and h["block"] == block]


def test_the_channel_says_what_its_offset_does_only_when_there_is_one():
    none = WV.cfo_words(0.0)
    assert "no CFO" in none and "not turned" in none and "leaks each" not in none
    assert "115 degrees" in WV.cfo_words(100e3)
    assert "12 degrees" in WV.cfo_words(10e3) and "less than 1 %" in WV.cfo_words(1e3) and "1.2 degrees" in WV.cfo_words(1e3)
    assert "less than 0.1 degrees" in WV.cfo_words(1.0) and "-115 degrees" in WV.cfo_words(-100e3)


@pytest.mark.parametrize("cfo", (10e3, 100e3, -100e3, 300e3))
def test_the_leak_said_is_the_one_an_fft_measures(cfo):
    n = np.arange(WV.NFFT)
    got = np.abs(np.fft.fft(np.exp(2j * np.pi * cfo * n / WV.FS))) / WV.NFFT      # one tone, moved by the offset
    said = int(re.search(r"leaks (\d+) %", WV.cfo_words(cfo))[1])
    assert abs(said - 100 * got[1 if cfo > 0 else -1]) <= 0.5


@data
def test_the_clean_preset_never_says_its_offset_turns_the_symbols(live):
    put(live, "channel", "cfo_hz", 0.0)
    assert all("There is no CFO" in h["caption"] and "The CFO" not in h["caption"] for h in views(live, "constellation", "channel"))


@data
def test_a_trigger_before_the_packet_has_its_reason_on_the_panel_and_in_the_stage(live):
    for h, c in zip(views(live, "correlation", "sync"), live.session.caps):
        lead = c["truth"]["packet"] - c["taps"]["start"]
        assert 0 < lead < 64 and f"{lead} samples before the packet's first" in h["note"]
    assert "over the 64 samples from it on" in live.stage_view(0, "detect")["views"][0]["note"]
    y = np.asarray(live.session.caps[0]["taps"]["y"])       # the reason itself: a sample past the 64 changes nothing
    a, b = y.copy(), y.copy()
    a[100 + 63] += 5; b[100 + 64] += 5
    r = [M.detect_ratio(live.l0, v)[100] for v in (y, a, b)]
    assert r[0] != r[1] and np.isclose(r[0], r[2])
    put(live, "source", "packet", False)
    assert not any("before the packet" in h.get("note", "") for h in views(live, "correlation", "sync"))


@data
def test_the_position_help_says_what_parts_a_found_packet_from_a_refused_one(live):
    found, refused, none = (next(b for b in live._bands().split("; ") if b.startswith(at)) for at in ("501..", "3050..", "3600.."))
    assert "enough is left to find it" in found and "still found" in found
    assert "fewer than the 640 samples" in refused and "refused" in refused and "no packet found" in none
    rng = np.random.default_rng(1)
    for start, ok in ((2950, True), (3050, False), (3500, False)):      # said of the model as it runs
        x = np.concatenate([np.zeros(start), live.V.packet(live.V.REQUEST["mbps"], live.V.REQUEST["length"], rng)])[:3700]
        x = x + 1e-3 * (rng.normal(size=x.size) + 1j * rng.normal(size=x.size))
        t = M.taps(live.l0, x)
        assert (t["refused"] is None) == ok and (len(t["y"]) - t["start"] >= live.l0.SEARCH_LEN) == ok, (start, t["refused"])


def test_the_receiving_mac_points_to_the_preset_that_uses_more_of_its_stages(tmp_path):
    from radiolab.demos.wifi_live import Live
    live = Live(tmp_path)
    list(live.factory("model"))
    m = live.inside.api("GET", "/api/mac_rx/minis", {"packet": ["0"]})[1]
    idle = sum("unused" in v for v in m["minis"].values())
    assert idle > len(m["minis"]) / 2 and f"{idle} of these" in m["hint"] and "MAC fragmentation stress" in m["hint"]
    assert live.apply_preset("mac_fragmentation")[0] == 200
    list(live.factory("model"))
    m = live.inside.api("GET", "/api/mac_rx/minis", {"packet": ["0"]})[1]
    assert "hint" not in m and sum("unused" in v for v in m["minis"].values()) < idle


def node(js):
    r = subprocess.run(["node", "-e", js, str(WEB)], capture_output=True, text=True)
    assert not r.returncode, r.stderr[-800:]
    return r.stdout.split()


@needs_node
def test_a_listing_asked_for_later_is_not_drawn_over_and_an_open_stage_follows_the_backend():
    assert node("""const fs=require("fs"),vm=require("vm");const held=[];let be="math";
const el=()=>({kids:[],replaceChildren(){this.kids=[]},append(...k){this.kids.push(...k)},set innerHTML(v){this.kids=[v]}});
const c={document:{getElementById:()=>({value:be}),createElement:()=>el()},api:(x)=>x,console,
 fetch:(q)=>new Promise((ok)=>held.push(()=>ok({ok:true,text:async()=>JSON.stringify({description:q.slice(-1)+held.length})})))};
vm.createContext(c);vm.runInContext(fs.readFileSync(process.argv[1]+"/code.js","utf8")+";globalThis.Code=Code",c);
const box=el();(async()=>{const a=c.Code.into(box,"stage=a");be="rtl";const b=c.Code.into(box,"stage=a");
held[1]();await b;const kept=box.kids[0];held[0]();const late=await a;console.log(late===null,box.kids[0]===kept);})();""") == ["true", "true"]
    sub, app = (WEB / "subgraph.js").read_text(), (WEB / "app.js").read_text()
    assert "k.dataset.backend !== document" in sub and "Sub.recode()" in app


@needs_node
def test_the_registry_is_not_asked_for_before_the_session_is_there():
    js = (WEB / "chain_edit.js").read_text()
    fn = js[js.index("async function kindsOnce"):js.index("  function init() {")]
    assert node("let early=0,K,calls=0;const kinds={},S={header:null},later=[],Graph={rebuild(){}},$=()=>({});"
                "const setTimeout=(f)=>later.push(f),call=async()=>{calls++;return [200,{kinds:[]}]};" + fn +
                "(async()=>{await kindsOnce();console.log(calls);S.header={};await later.pop()();console.log(calls)})()") == ["0", "1"]


@needs_node
def test_a_press_on_a_block_whose_chain_was_just_replaced_is_no_error():
    js = (WEB / "graph.js").read_text()
    fn = js[js.index("  function drag(node, name) {"):]
    fn = fn[:fn.index("\n  }\n") + 5]
    assert node("const HOLD_MS=500,HOLD_PX=8,pos={},spec={editable:false},capturePointer=()=>{};const on={};" + fn +
                "drag({addEventListener:(k,f)=>{on[k]=f}},'gone');on.pointerdown({clientX:1,clientY:1,pointerType:'mouse'});"
                "console.log('ok')") == ["ok"]


@needs_node
def test_a_marker_label_lies_on_a_box_so_the_trace_never_crosses_it():
    assert node("""const vm=require("vm"),fs=require("fs");const said=[];
const g=new Proxy({font:"10px x",measureText:(t)=>({width:6*String(t).length}),fillText:(t,x,y)=>said.push(["t",t,x,y]),fillRect:(x,y,w,h)=>said.push(["r",x,y,w,h])},{get:(o,k)=>k in o?o[k]:()=>{},set:()=>true});
const c={console,getComputedStyle:()=>({getPropertyValue:()=>""}),devicePixelRatio:1,document:{documentElement:{style:{setProperty(){}}},createElement:()=>({})}};
c.window=c;vm.createContext(c);for(const f of ["matlab_colors.js","plots.js"])vm.runInContext(fs.readFileSync(process.argv[1]+"/"+f,"utf8"),c);
const cv={getContext:()=>g,clientWidth:400,clientHeight:150,getBoundingClientRect:()=>({width:400,height:150}),style:{},dataset:{}};g.canvas=cv;
vm.runInContext("Plots",c).line(cv,[{data:Array(100).fill(1),color:"#000"}],null,["",""],{marks:{markers:[{i:5,label:"L-SIG"}]}});
const i=said.findIndex((s)=>s[1]==="L-SIG"),[,,x,y]=said[i],b=said[i-1];
console.log(b[0]==="r"&&b[1]<=x&&b[1]+b[3]>=x+30&&b[2]<y-7&&b[2]+b[4]>=y);""") == ["true"]


def test_the_preset_menu_and_the_switch_have_a_finger_s_size():
    css = (WEB / "style.css").read_text()
    coarse = css[css.index("@media (pointer: coarse) {       /* a finger's size */"):]
    coarse = coarse[:coarse.index("\n}")]
    assert re.search(r"\.ge-preset select \{ min-height: 32px", coarse) and re.search(r"\.switch \{[^}]*height: 32px", coarse)
