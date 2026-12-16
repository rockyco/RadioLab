# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""SigMF (v1.2.0) recordings: one .sigmf-data, one .sigmf-meta, one annotation per packet.

Datatypes: ``cf32_le`` holds complex samples (numpy complex64, shape (N,)); ``ci16_le``
holds fixed-point I/Q words (numpy int16, shape (N, 2), I then Q). Annotation dicts use
short keys -- sample_start, sample_count, label -- mapped to ``core:``; every other key
(psdu_sha256, cfg, ...) goes to the ``algosilicon:`` extension namespace. A key that
already carries a namespace (``x:y``) is kept as given.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np

SIGMF_VERSION = "1.2.0"
NAMESPACE = "algosilicon"
DATATYPES = {"cf32_le": np.dtype("<c8"), "ci16_le": np.dtype("<i2")}
_CORE_KEYS = {"sample_start", "sample_count", "label", "comment", "freq_lower_edge", "freq_upper_edge"}


def _paths(base: Path) -> tuple[Path, Path]:
    base = Path(base)
    return Path(f"{base}.sigmf-data"), Path(f"{base}.sigmf-meta")


def _check_samples(samples: np.ndarray, datatype: str) -> np.ndarray:
    if datatype not in DATATYPES:
        raise ValueError(f"datatype {datatype!r} not in {sorted(DATATYPES)}")
    x = np.asarray(samples)
    if datatype == "cf32_le":
        if not np.iscomplexobj(x) or x.ndim != 1:
            raise ValueError("cf32_le wants a 1-D complex array")
        return x.astype(DATATYPES[datatype], copy=False)
    if x.dtype != np.int16 or x.ndim != 2 or x.shape[1] != 2:
        raise ValueError("ci16_le wants an int16 array of shape (N, 2)")
    return x.astype(DATATYPES[datatype], copy=False)


def _jsonable(v):
    if isinstance(v, np.generic):
        return v.item()
    if isinstance(v, dict):
        return {str(k): _jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_jsonable(x) for x in v]
    return v


def _annotation(a: dict, n: int) -> dict:
    for k in ("sample_start", "sample_count"):
        if k not in a:
            raise ValueError(f"annotation {a!r} lacks {k}")
    start, count = int(a["sample_start"]), int(a["sample_count"])
    if start < 0 or count < 0 or start + count > n:
        raise ValueError(f"annotation [{start}, {start + count}) lies outside {n} samples")
    out = {}
    for k, v in a.items():
        if ":" in k:
            key = k
        elif k in _CORE_KEYS:
            key = f"core:{k}"
        else:
            key = f"{NAMESPACE}:{k}"
        out[key] = _jsonable(v)
    out["core:sample_start"], out["core:sample_count"] = start, count
    return out


def write_sigmf(base: Path, samples: np.ndarray, rate_hz: float, annotations: list[dict],
                datatype: str) -> None:
    x = _check_samples(samples, datatype)
    n = x.shape[0]
    ann = sorted((_annotation(a, n) for a in annotations), key=lambda d: d["core:sample_start"])
    raw = x.tobytes()
    meta = {
        "global": {
            "core:datatype": datatype,
            "core:sample_rate": float(rate_hz),
            "core:version": SIGMF_VERSION,
            "core:num_channels": 1,
            "core:sha512": hashlib.sha512(raw).hexdigest(),
            "core:recorder": "algosilicon-radio-lab",
            "core:extensions": [{"name": NAMESPACE, "version": "1.0.0", "optional": True}],
        },
        "captures": [{"core:sample_start": 0}],
        "annotations": ann,
    }
    data_path, meta_path = _paths(base)
    data_path.parent.mkdir(parents=True, exist_ok=True)
    data_path.write_bytes(raw)
    meta_path.write_text(json.dumps(meta, indent=2) + "\n")


def read_sigmf(base: Path) -> tuple[np.ndarray, dict]:
    data_path, meta_path = _paths(base)
    meta = json.loads(meta_path.read_text())
    datatype = meta["global"]["core:datatype"]
    if datatype not in DATATYPES:
        raise ValueError(f"{meta_path}: datatype {datatype!r} not supported")
    raw = data_path.read_bytes()
    want = meta["global"].get("core:sha512")
    if want is not None and hashlib.sha512(raw).hexdigest() != want:
        raise ValueError(f"{data_path}: sha512 does not match the meta")
    dt = DATATYPES[datatype]
    item = dt.itemsize * (2 if datatype == "ci16_le" else 1)
    if len(raw) % item:
        raise ValueError(f"{data_path}: {len(raw)} bytes is not a whole number of samples")
    x = np.frombuffer(raw, dtype=dt).copy()
    if datatype == "ci16_le":
        x = x.reshape(-1, 2)
    return x.astype(dt.newbyteorder("="), copy=False), meta
