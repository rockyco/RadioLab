# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""A low-orbit satellite's pass over a dish, and where the Ku-band signal and receiver models are found.

The models are AlgoSilicon's and are not in this repository: ``RADIOLAB_STARLINK`` names the checkout that holds them;
while it is unset, AlgoSilicon's prebuilt wheel (``algosilicon_starlink``, compiled extensions only) is taken where installed. Without
either the pass is still computed here and every other block says that its model is not installed.

Geometry: a circular orbit through the zenith over a spherical Earth that does not turn; no atmosphere. The carrier is the centre of the channel used in the published recordings.
"""
from __future__ import annotations

import importlib
import importlib.util
import math
import os
import sys
from pathlib import Path

from .earth import EARTH_M, LIGHT, MU

ENV = "RADIOLAB_STARLINK"
PACKAGE = "algosilicon_starlink"            # the wheel
MODULE = "*/*/starlink_ku/demo_link.py"    # where in that checkout
CARRIER_HZ = 11.325e9
LEVEL_KM = 550.0                           # the height at which the level "overhead" is stated
ABSENT = "the signal and receiver models are AlgoSilicon's and are not part of this repository; without them only the pass is computed"


def speed(altitude_m: float) -> float:
    """Speed along a circular orbit, m/s."""
    return math.sqrt(MU / (EARTH_M + altitude_m))


def distance(altitude_m: float, t: float) -> tuple[float, float, float]:
    """(range m, its rate m/s, elevation deg) of the satellite ``t`` seconds after it stood overhead (before: negative)."""
    a = EARTH_M + altitude_m
    turn = speed(altitude_m) / a
    d = math.sqrt(EARTH_M ** 2 + a ** 2 - 2 * EARTH_M * a * math.cos(turn * t))
    return d, EARTH_M * a * math.sin(turn * t) * turn / d, math.degrees(math.asin(max(-1.0, min(1.0, (a * math.cos(turn * t) - EARTH_M) / d))))


def pass_at(altitude_km: float, t: float) -> dict:
    """What the distance and the speed do to the signal: Doppler, its rate, and the loss against a satellite 550 km overhead."""
    h, step = altitude_km * 1e3, 1e-3
    d, rate, elevation = distance(h, t)
    later = distance(h, t + step)[1]
    angle = speed(h) / (EARTH_M + h) * t
    return {"t": t, "altitude_km": altitude_km, "speed_kmh": speed(h) * 3.6, "range_m": d, "range_rate": rate, "elevation": elevation, "angle": angle,
            "doppler_hz": -rate / LIGHT * CARRIER_HZ, "rate_hz_s": -(later - rate) / step / LIGHT * CARRIER_HZ, "loss_db": 20 * math.log10(d / (LEVEL_KM * 1e3))}


def link():
    """The model module, or None where it is not installed."""
    root = os.environ.get(ENV)
    if not root:
        return importlib.import_module(PACKAGE) if importlib.util.find_spec(PACKAGE) else None
    path = next(iter(sorted(Path(root).glob(MODULE))), None)
    if path is None:
        return None                        # a directory named explicitly is the one place looked in
    name = "radiolab_private_starlink_link"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]
