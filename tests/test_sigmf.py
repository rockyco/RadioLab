# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""SigMF I/O: round trip, core fields, per-packet annotations."""
import hashlib
import json

import numpy as np
import pytest

from radiolab.io import read_sigmf, write_sigmf


def _annotations():
    # given out of order on purpose: SigMF wants them sorted by sample_start
    return [
        {"sample_start": 500, "sample_count": 300, "label": "pkt1",
         "psdu_sha256": hashlib.sha256(b"b").hexdigest(), "cfg": {"mcs": 3, "length": 100}},
        {"sample_start": 0, "sample_count": 400, "label": "pkt0",
         "psdu_sha256": hashlib.sha256(b"a").hexdigest(), "cfg": {"mcs": 0, "length": 50}},
    ]


def _cf32():
    rng = np.random.default_rng(1)
    return (rng.standard_normal(1000) + 1j * rng.standard_normal(1000)).astype(np.complex64)


def _ci16():
    rng = np.random.default_rng(2)
    return rng.integers(-32768, 32767, size=(1000, 2), endpoint=True).astype(np.int16)


@pytest.mark.parametrize("datatype,make", [("cf32_le", _cf32), ("ci16_le", _ci16)])
def test_round_trip_is_equal(tmp_path, datatype, make):
    x = make()
    base = tmp_path / "session"
    write_sigmf(base, x, 20e6, _annotations(), datatype)
    assert (tmp_path / "session.sigmf-data").stat().st_size == x.nbytes
    y, meta = read_sigmf(base)
    assert y.dtype == x.dtype and y.shape == x.shape
    assert np.array_equal(x, y)
    assert meta["global"]["core:datatype"] == datatype


def test_meta_core_fields_and_annotations(tmp_path):
    base = tmp_path / "s"
    write_sigmf(base, _cf32(), 20e6, _annotations(), "cf32_le")
    meta = json.loads((tmp_path / "s.sigmf-meta").read_text())
    g = meta["global"]
    assert g["core:datatype"] == "cf32_le"
    assert g["core:sample_rate"] == 20e6
    assert g["core:version"] == "1.2.0"
    assert any(e["name"] == "algosilicon" for e in g["core:extensions"])
    assert meta["captures"] == [{"core:sample_start": 0}]
    ann = meta["annotations"]
    assert len(ann) == 2  # one per packet
    assert [a["core:sample_start"] for a in ann] == [0, 500]
    for a, src in zip(ann, sorted(_annotations(), key=lambda d: d["sample_start"])):
        assert a["core:sample_count"] == src["sample_count"]
        assert a["core:label"] == src["label"]
        assert a["algosilicon:psdu_sha256"] == src["psdu_sha256"]
        assert a["algosilicon:cfg"] == src["cfg"]


def test_write_rejects_wrong_sample_form(tmp_path):
    with pytest.raises(ValueError):
        write_sigmf(tmp_path / "a", _cf32(), 20e6, [], "ci16_le")
    with pytest.raises(ValueError):
        write_sigmf(tmp_path / "b", _ci16(), 20e6, [], "cf32_le")
    with pytest.raises(ValueError):
        write_sigmf(tmp_path / "c", _cf32(), 20e6, [], "cu8")


def test_write_rejects_annotation_outside_the_data(tmp_path):
    bad = [{"sample_start": 900, "sample_count": 200, "label": "p", "psdu_sha256": "0" * 64}]
    with pytest.raises(ValueError):
        write_sigmf(tmp_path / "a", _cf32(), 20e6, bad, "cf32_le")
