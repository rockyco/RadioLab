# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""rx_taps.json maps the taps of rx_public.receive(rx, taps=True) onto the RX's public stages (rx_stages.json): it
keys every stage of the graph and nothing else, each tap in the stage its name starts with, no tap twice; the stage
graph's edges join its own stages. The public RX is coarse stages only: no file here names a leaf of the RTL (the
harness's tests/test_wifi_rx_taps.py holds the taps themselves to the model)."""
from __future__ import annotations

import json
from pathlib import Path

WIFI = Path(__file__).resolve().parents[1] / "radiolab" / "models" / "wifi"
STAGES = json.loads((WIFI / "rx_stages.json").read_text())
TAPS = json.loads((WIFI / "rx_taps.json").read_text())
IDS = [n["id"] for n in STAGES["nodes"]]


def test_the_taps_key_exactly_the_stages():
    assert list(TAPS["stages"]) == IDS and TAPS["graph"] == "rx_stages.json"
    taps = [t for ts in TAPS["stages"].values() for t in ts]
    assert len(taps) == len(set(taps))
    for stage, ts in TAPS["stages"].items():
        assert all(t.startswith(stage + ".") for t in ts), stage


def test_the_stage_graph_is_coarse():
    assert set(STAGES) == {"schema", "rtl_pin", "nodes", "edges"}
    assert all(set(n) == {"id", "label", "function"} and n["function"] for n in STAGES["nodes"])
    assert all(e["src"] in IDS and e["dst"] in IDS and e["src"] != e["dst"] for e in STAGES["edges"])
    assert not (WIFI / "rx_graph.json").exists()
