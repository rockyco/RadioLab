# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The Wi-Fi profile's block kinds (radiolab.flow.registry) and its default chain (chains/wifi_link.json).

The link's own blocks (source, mac, tx, channel, rx, compare, mac_rx) are registered as they were wired in code, so the
default chain builds the same graph; the profile's hooks (wifi_live.Live.required) name the ones a chain must keep.
The composable kinds sit on the c64 stream in series between tx and rx, in any order: the channel split into its
impairments (multipath, awgn, cfo, phase_noise, interferer: wifi_channel_blocks, each formula there) and
``iq_imbalance``, a receiver's I/Q gain and phase mismatch:

    y = mu * x + nu * conj(x),  mu = (1 + g e^{-j phi}) / 2,  nu = (1 - g e^{+j phi}) / 2,  g = 10^(gain_db / 20)

that is, I is kept and Q becomes g (Q cos phi - I sin phi); the image of a tone at f lands at -f, |nu / mu|^2 below
it (the image rejection ratio). gain_db = phase_deg = 0 is the identity.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

from ..core import Block, Frame, Port
from ..flow import chain as C
from ..flow.registry import Kind, Registry
from . import wifi as W
from . import wifi_channel_blocks as CB
from .wifi_knobs import CFO_MAX_HZ, DELAY_SPREADS_NS
from .wifi_live import DECLARES, TITLES, VIEWS

CHAINS = Path(__file__).with_name("chains")
DEFAULT_CHAIN_PATH = CHAINS / "wifi_link.json"
IQ_GAIN_DB_MAX, IQ_PHASE_DEG_MAX = 3.0, 10.0


def iq_imbalance(frames, gain_db=0.0, phase_deg=0.0):
    """Each frame through the I/Q mismatch above; its samples' meta kept (packet, sample_start, ...)."""
    g, phi = 10.0 ** (float(gain_db) / 20.0), np.deg2rad(float(phase_deg))
    mu, nu = (1 + g * np.exp(-1j * phi)) / 2, (1 - g * np.exp(1j * phi)) / 2
    out = []
    for f in frames:
        x = np.asarray(f.data, np.complex128)
        out.append(Frame((mu * x + nu * np.conj(x)).astype(np.complex64), dict(f.meta)))
    return out


def image_rejection_db(gain_db: float, phase_deg: float) -> float:
    """10 log10 |mu|^2 / |nu|^2 of ``iq_imbalance`` at these settings (infinite at the identity)."""
    g, phi = 10.0 ** (gain_db / 20.0), np.deg2rad(phase_deg)
    mu, nu = (1 + g * np.exp(-1j * phi)) / 2, (1 - g * np.exp(1j * phi)) / 2
    return float("inf") if abs(nu) == 0 else float(10 * np.log10(abs(mu) ** 2 / abs(nu) ** 2))


def _num(name, typ, lo, hi):
    return {"name": name, "type": typ, "min": lo, "max": hi}


def _kind(name, inputs, outputs, fn, params=None, knobs=(), note="", title=None, views=None):
    """A kind; its check-(a) declaration is the profile's (wifi_live.DECLARES), by the kind's name."""
    def make(block: str, p: dict) -> Block:
        backends = {n: W._rx(n) for n in W.RX_DECODERS} if fn is None else {"math": fn}   # rx: every decoder now
        return Block(block, list(inputs), list(outputs), backends, p)
    return Kind(name, title or TITLES.get(name, name), tuple(inputs), tuple(outputs), make, dict(params or {}),
                tuple(knobs), tuple(VIEWS.get(name, []) if views is None else views),
                name in ("rx", "mac_rx"), note, dict(DECLARES.get(name, {})))


C64 = Port("in", "c64", W.RATE_HZ)
REGISTRY = Registry([
    _kind("source", [], [Port("data", "u8")], W.source, {"kind": "random", "packets": [], "media": []},
          note="the TX data: random octets, an image or a video (the page's source knobs)"),
    _kind("mac", [Port("data", "u8")], [Port("psdu", "u8")], W.mac, {"kind": "FCS only", "cfg": None},
          note="the PSDU: the data and its FCS, or 802.11 Data fragments"),
    _kind("tx", [Port("psdu", "u8")], [Port("samples", "c64", W.RATE_HZ), Port("payload", "u8")], W.tx,
          {"gap": W.GAP}, [_num("gap", "int", 200, 4000)], "the 802.11 a/n/ac PPDU of each PSDU"),
    _kind("channel", [C64], [Port("out", "c64", W.RATE_HZ)], W.channel, dict(W.scenario()["channel"]),
          [_num("snr_db", "float", -5.0, 40.0), _num("cfo_hz", "float", -CFO_MAX_HZ, CFO_MAX_HZ),
           {"name": "delay_spread_ns", "type": "enum", "allowed": list(DELAY_SPREADS_NS)},
           _num("seed", "int", 0, 2 ** 31 - 1)], "multipath, CFO and AWGN over the whole recording"),
    _kind("rx", [C64], [Port("bytes", "u8"), Port("constellation", "c64"), Port("correlation", "f32")], None,
          note="the receiver: math, or the RTL run / board where they are offered"),
    _kind("compare", [Port("tx", "u8", label="sent"), Port("rx", "u8", label="received")], [Port("result", "f32")], W.compare,
          note="the decoded bytes against the sent MPDU, and the FCS"),
    _kind("mac_rx", [Port("sent", "u8"), Port("rx", "u8", label="received")], [Port("data", "u8")], W.mac_rx, {"kind": "FCS only"},
          note="what the receiving MAC keeps of each packet"),
    _kind("iq_imbalance", [C64], [Port("out", "c64", W.RATE_HZ)], iq_imbalance, {"gain_db": 0.0, "phase_deg": 0.0},
          [_num("gain_db", "float", 0.0, IQ_GAIN_DB_MAX), _num("phase_deg", "float", -IQ_PHASE_DEG_MAX, IQ_PHASE_DEG_MAX)],
          "I/Q gain and phase mismatch, y = mu x + nu conj(x); 0 dB and 0 deg pass the samples unchanged",
          title="I/Q imbalance", views=()),
    *[_kind(name, [C64], [Port("out", "c64", W.RATE_HZ)], fn, params, knobs, note, title=title, views=())
      for name, fn, params, knobs, note, title in CB.KINDS],
])


def default_chain() -> dict:
    return C.load(DEFAULT_CHAIN_PATH)


def graph(chain: dict | None = None):
    """The Graph of ``chain`` (checked against the registry; default: the link's own chain file)."""
    chain = default_chain() if chain is None else chain
    return C.build(C.check(chain, REGISTRY), REGISTRY)
