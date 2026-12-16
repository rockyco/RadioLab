# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The channel split into blocks (radiolab/demos/wifi_channel_blocks.py), the generated sources (wifi.prbs_bits,
wifi.generated) and the chains that leave out the profile's optional blocks (wifi_live.Live.OPTIONAL).

Every tolerance is derived: complex64 rounding from np.finfo, a statistic from its sample count (five standard
deviations of the estimator)."""
import pathlib

import numpy as np
import pytest

from radiolab.core import Frame
from radiolab.demos import wifi as W
from radiolab.demos import wifi_blocks as WB
from radiolab.demos import wifi_channel_blocks as CB
from radiolab.demos.wifi_live import NO_MAC_MEDIA, Live
from radiolab.flow import chain as C
from radiolab.models.wifi import channel as model

FS = CB.FS
EPS = np.finfo(np.complex64).eps          # one complex64 rounding, relative
Z = 5.0                                   # a statistic is held to five standard deviations of its estimator


def _signal(n=20_000, gaps=True, seed=3):
    """Two packets of complex Gaussian samples (unit power) with a zero gap after each, as the link records."""
    g = np.random.default_rng(seed).standard_normal((2, n))
    x = ((g[0] + 1j * g[1]) / np.sqrt(2)).astype(np.complex64)
    if gaps:
        x[n // 2 - 500:n // 2] = 0
        x[-500:] = 0
    return x


def _frames(x):
    half = x.size // 2
    return [Frame(x[:half], {"packet": 0, "sample_start": 0}), Frame(x[half:], {"packet": 1, "sample_start": half})]


def _run(fn, x, **params):
    out = fn(_frames(x), **params)
    assert [f.meta["packet"] for f in out] == [0, 1] and all(f.data.dtype == np.complex64 for f in out)
    return np.concatenate([f.data for f in out])


def _identity(name):
    return {"multipath": {"delay_spread_ns": 0.0}, "awgn": {"snr_db": CB.AWGN_OFF_DB}, "cfo": {"cfo_hz": 0.0},
            "phase_noise": {"linewidth_hz": 0.0}, "interferer": {"duty": 0.0}}[name]


# -- each block: its identity, then its formula ---------------------------------------------------------------------
@pytest.mark.parametrize("name, fn", [(k[0], k[1]) for k in CB.KINDS])
def test_identity_is_bit_exact(name, fn):
    x = _signal()
    assert np.array_equal(_run(fn, x, **_identity(name)), x)


def test_awgn_snr_measured():
    x, snr_db = _signal(), 10.0
    y = _run(CB.awgn, x, snr_db=snr_db, seed=5)
    noise = (y.astype(np.complex128) - x)
    p = CB.signal_power(x.astype(np.complex128))
    measured = p / np.mean(np.abs(noise) ** 2)
    # mean |n|^2 over N complex Gaussian samples: relative std 1/sqrt(N)
    assert abs(measured / 10 ** (snr_db / 10) - 1) < Z / np.sqrt(x.size)


def test_cfo_from_the_phase_slope():
    n, f = 8000, 123_456.0
    x = np.exp(2j * np.pi * np.random.default_rng(1).uniform(size=n)).astype(np.complex64)
    y = _run(CB.cfo, x, cfo_hz=f)
    phase = np.unwrap(np.angle(y.astype(np.complex128) * np.conj(x)))
    slope = np.polyfit(np.arange(n), phase, 1)[0]
    # each sample's phase is off by at most one rounding: a least-squares slope then by at most 3 eps / n
    assert abs(slope * FS / (2 * np.pi) - f) <= 3 * EPS / n * FS / (2 * np.pi)
    ref = (x * np.exp(2j * np.pi * f * np.arange(n) / FS)).astype(np.complex64)
    assert np.allclose(y, ref, rtol=0, atol=2 * EPS)


@pytest.mark.parametrize("linewidth_hz", [100.0, CB.LINEWIDTH_MAX_HZ])
def test_phase_noise_increment_variance(linewidth_hz):
    n = 40_000
    x = np.exp(2j * np.pi * np.random.default_rng(2).uniform(size=n)).astype(np.complex64)
    y = _run(CB.phase_noise, x, linewidth_hz=linewidth_hz, seed=9)
    phi = np.unwrap(np.angle(y.astype(np.complex128) * np.conj(x)))
    assert abs(phi[0]) <= 2 * EPS
    w = np.diff(phi)
    want = 2 * np.pi * linewidth_hz / FS
    # the sample variance of N normal increments: relative std sqrt(2 / (N - 1)); the rounding adds (2 eps)^2
    assert abs(np.var(w) - want) < Z * np.sqrt(2 / (w.size - 1)) * want + 4 * EPS ** 2


def _band(d, offset):
    spec = np.abs(np.fft.fft(d)) ** 2
    f = np.fft.fftfreq(d.size, 1 / FS)
    return spec, (f - offset + FS / 2) % FS - FS / 2, f


@pytest.mark.parametrize("kind", CB.INTERFERER_KINDS)
def test_interferer_power_and_offset(kind):
    x, offset, power_db, bw = _signal(gaps=False), 3.0e6, -6.0, 2.0e6
    y = _run(CB.interferer, x, kind=kind, offset_hz=offset, power_db=power_db, bandwidth_hz=bw, duty=1.0, seed=4)
    d = y.astype(np.complex128) - x
    p_i = CB.signal_power(x.astype(np.complex128)) * 10 ** (power_db / 10)
    # duty 1: the whole interferer, scaled to p_i exactly; left are the output's roundings
    assert abs(np.mean(np.abs(d) ** 2) / p_i - 1) < 8 * EPS * np.max(np.abs(y)) / np.sqrt(p_i)
    spec, dist, f = _band(d, offset)
    if kind == "tone":
        assert abs(f[np.argmax(spec)] - offset) <= FS / d.size / 2
    else:   # all its energy in offset +- bw/2, centred on offset (the rounding floor out of band)
        inside = np.abs(dist) <= bw / 2 + FS / d.size
        # out of band only the output's roundings: their energy at most (eps max|y|)^2 a sample (Parseval)
        assert spec[~inside].sum() / spec.sum() <= (2 * EPS * np.max(np.abs(y))) ** 2 / p_i
        centre = np.sum(dist[inside] * spec[inside]) / spec[inside].sum()
        assert abs(centre) < Z * bw / np.sqrt(inside.sum())


@pytest.mark.parametrize("duty, period_us", [(0.25, 10.0), (0.5, 3.0), (1.0, 50.0)])
def test_interferer_duty_respected(duty, period_us):
    x = _signal(gaps=False)
    y = _run(CB.interferer, x, kind="tone", duty=duty, period_us=period_us, power_db=0.0)
    on = (y.astype(np.complex128) - x) != 0
    period = int(round(period_us * 1e-6 * FS))
    assert np.array_equal(on, (np.arange(x.size) % period) < duty * period)


# -- in series: the composite channel ------------------------------------------------------------------------------
def _series(x, mp, cf, snr, seed):
    fr = _frames(x)
    for fn, p in ((CB.multipath, {"delay_spread_ns": mp, "seed": seed}), (CB.cfo, {"cfo_hz": cf}),
                  (CB.awgn, {"snr_db": snr, "seed": seed})):
        fr = fn(fr, **p)
    return np.concatenate([f.data for f in fr])


def test_series_at_delay_zero_is_the_composite_channel():
    x = _signal()
    y = _series(x, 0.0, 30e3, 20.0, 7)
    ref = model.apply(x, snr_db=20.0, cfo_hz=30e3, delay_spread_ns=0, seed=7)
    # three complex64 roundings in series against one complex128 result
    assert np.max(np.abs(y - ref)) <= 3 * EPS * np.max(np.abs(ref))


def test_multipath_taps_are_the_channel_taps():
    x = np.zeros(64, np.complex64)
    x[0] = 1
    h = np.concatenate([f.data for f in CB.multipath([Frame(x, {"packet": 0})], delay_spread_ns=100.0, seed=11)])
    want = model.taps(100.0, np.random.Generator(np.random.PCG64(11)), FS)
    step = int(round(model.TAP_SPACING_NS * 1e-9 * FS))
    assert np.allclose(h[::step][:want.size], want, rtol=0, atol=EPS)
    assert not np.any(np.delete(h, np.arange(0, want.size * step, step)))


def _cfo_estimate(y, s0):
    """The CFO of y against its noiseless, CFO-free signal s0 (lag-1 product) and the estimator's std at noise
    variance sigma2 per complex sample: z = y conj(s0), c = sum z[n+1] conj(z[n])."""
    z = y * np.conj(s0)
    c = np.sum(z[1:] * np.conj(z[:-1]))
    return np.angle(c) * FS / (2 * np.pi), c


def test_series_with_multipath_on_matches_by_statistics():
    x, snr_db, f, d, seed = _signal(), 15.0, 40e3, 150.0, 13
    y = _series(x, d, f, snr_db, seed).astype(np.complex128)
    ref = model.apply(x, snr_db=snr_db, cfo_hz=f, delay_spread_ns=d, seed=seed)
    s0 = np.concatenate([fr.data for fr in CB.multipath(_frames(x), delay_spread_ns=d, seed=seed)]).astype(complex)
    s = s0 * np.exp(2j * np.pi * f * np.arange(x.size) / FS)
    p = CB.signal_power(s)
    sigma2 = p / 10 ** (snr_db / 10)
    a, b = np.abs(s0[1:]) ** 2, np.abs(s0[:-1]) ** 2
    for out in (y, ref):                    # the blocks and the composite: one signal, two noise draws
        noise = out - s
        assert abs(p / np.mean(np.abs(noise) ** 2) / 10 ** (snr_db / 10) - 1) < Z / np.sqrt(x.size)
        est, c = _cfo_estimate(out, s0)
        std = np.sqrt(sigma2 * np.sum(a * b * (a + b)) / 2) / np.abs(c)
        assert abs(est - f) < Z * std * FS / (2 * np.pi)


# -- the generated sources ------------------------------------------------------------------------------------------
@pytest.mark.parametrize("name, degree, tap, period", [(n, *W.PRBS[n], (1 << W.PRBS[n][0]) - 1) for n in W.PRBS])
def test_prbs_period_and_recurrence(name, degree, tap, period):
    s = W.prbs_bits(3 * period, name, 77).astype(int)
    assert [int(b) for b in s[:degree]] == [(77 >> k) & 1 for k in range(degree)]
    assert all(s[k] == s[k - degree] ^ s[k - tap] for k in range(degree, s.size))
    assert np.array_equal(s[:period], s[period:2 * period])
    assert all(not np.array_equal(s[:period], np.roll(s[:period], p)) for p in range(1, period))
    with pytest.raises(ValueError, match="nonzero"):
        W.prbs_bits(8, name, 1 << degree)


def test_prbs_is_one_stream_lsb_first_across_packets():
    name, packets = next(iter(W.PRBS)), [{"seed": 0, "size": 100}, {"seed": 1, "size": 37}]
    got = np.concatenate([f.data for f in W.source([], kind="prbs", packets=packets, prbs=name, prbs_seed=5)])
    bits = W.prbs_bits(8 * got.size, name, 5).reshape(-1, 8)
    assert np.array_equal(got, (bits << np.arange(8)).sum(axis=1))


@pytest.mark.parametrize("pattern, want", [("0x00", lambda k: 0), ("0xFF", lambda k: 255),
                                           ("0x55", lambda k: 0x55), ("counter", lambda k: k % 256)])
def test_pattern_source(pattern, want):
    packets = [{"seed": 0, "size": 200}, {"seed": 1, "size": 150}]
    got = np.concatenate([f.data for f in W.source([], kind="pattern", packets=packets, pattern=pattern)])
    assert got.tolist() == [want(k) for k in range(350)]


def test_text_source():
    packets = [{"seed": 0, "size": 100}, {"seed": 1, "size": 200}]
    got = bytes(np.concatenate([f.data for f in W.source([], kind="text", packets=packets)]))
    assert got == (W.TEXT * 3)[:300] and got.isascii()


# -- chains on Live ------------------------------------------------------------------------------------------------
def _split(extra=(), params=None):
    """The default chain with its channel split: tx -> multipath -> cfo -> (extra) -> awgn -> rx."""
    params = {"awgn": {"snr_db": 40.0}, **(params or {})}
    ch = WB.default_chain()
    ch["blocks"] = [b for b in ch["blocks"] if b["name"] != "channel"]
    names = ["multipath", "cfo", *extra, "awgn"]
    ch["blocks"] += [{"name": n, "kind": n, **({"params": params[n]} if n in params else {})} for n in names]
    ch["edges"] = [e for e in ch["edges"] if "channel" not in (e["src"].split(".")[0], e["dst"].split(".")[0])]
    ch["edges"] += [{"src": s, "dst": t} for s, t in zip(["tx.samples"] + [f"{n}.out" for n in names],
                                                         [f"{n}.in" for n in names] + ["rx.in"])]
    return ch


NO_MAC = {"schema": "radiolab.chain/1", "blocks": [{"name": n, "kind": n} for n in ("source", "tx", "rx", "compare")],
          "edges": [{"src": "source.data", "dst": "tx.psdu"}, {"src": "tx.samples", "dst": "rx.in"},
                    {"src": "tx.payload", "dst": "compare.tx"}, {"src": "rx.bytes", "dst": "compare.rx"}]}


def _checker():
    live = Live.__new__(Live)           # the chain logic alone
    live.REGISTRY = WB.REGISTRY
    return live


@pytest.mark.parametrize("chain, values, order", [
    (_split(), {}, ["source", "mac", "tx", "multipath", "cfo", "awgn", "rx", "compare", "mac_rx"]),
    (_split(("phase_noise", "interferer"), {"phase_noise": {"linewidth_hz": 100.0},
                                            "interferer": {"duty": 0.5, "power_db": -30.0}}), {},
     ["multipath", "cfo", "phase_noise", "interferer", "awgn"]),
    (NO_MAC, {"source": {"data": "prbs"}}, ["source", "tx", "rx", "compare"]),
], ids=["split", "impairments", "no-mac-prbs"])
@pytest.mark.private   # needs the receiver model: skipped in a clone without it
def test_chain_checks_and_runs_every_packet_equal(tmp_path, chain, values, order):
    assert _checker().chain_faults(chain) == []
    live = Live(tmp_path, {**values, "tx": {"packets": 3}}, chain=chain)
    names = [b.name for b in live.graph.order()]
    assert [n for n in names if n in order] == order
    rows = live.session.run["per_packet"]
    assert len(rows) == 3 and all(r["status"] == "equal" for r in rows), rows
    assert live.view_block() == (None if chain is NO_MAC else "awgn")


# -- refusals ------------------------------------------------------------------------------------------------------
def _without(name):
    ch = WB.default_chain()
    ch["blocks"] = [b for b in ch["blocks"] if b["name"] != name]
    ch["edges"] = [e for e in ch["edges"] if name not in (e["src"].split(".")[0], e["dst"].split(".")[0])]
    return ch


@pytest.mark.parametrize("name, why", [("source", "DEFAULTS"), ("tx", "DEFAULTS"), ("rx", "BACKEND_BLOCK"),
                                       ("compare", "TAPS")])
def test_a_chain_missing_a_required_block_is_refused(name, why):
    found = _checker().chain_faults(_without(name))
    assert any(f.startswith(f"missing block {name!r}") and why in f for f in found), found


@pytest.mark.parametrize("name", Live.OPTIONAL)
def test_an_optional_name_of_another_kind_is_refused(name):
    """A block named for an optional profile block (here an I/Q imbalance before rx) must be of that kind."""
    ch = _without(name)
    if name == "mac":
        ch["edges"].append({"src": "source.data", "dst": "tx.psdu"})
    feed = next(e for e in ch["edges"] if e["dst"] == "rx.in") if name != "channel" else None
    if feed:
        feed["dst"] = f"{name}.in"
    ch["blocks"].append({"name": name, "kind": "iq_imbalance"})
    ch["edges"] += [{"src": "tx.samples", "dst": f"{name}.in"}] if feed is None else []
    ch["edges"].append({"src": f"{name}.out", "dst": "rx.in"})
    assert C.faults(ch, WB.REGISTRY, _checker().required()) == []      # a well-formed chain ...
    found = _checker().chain_faults(ch)                                # ... refused by the profile alone
    assert found == [f"block {name!r} is of kind 'iq_imbalance': the profile's {name!r} is of kind {name!r} (its "
                     f"knobs and views are that kind's); name this block otherwise"], found



def test_knob_of_an_absent_block_and_media_without_mac_are_refused(tmp_path):
    live = Live(tmp_path, {"tx": {"packets": 2}}, chain=NO_MAC)
    res = live.control({"cmd": "set", "block": "channel", "param": "snr_db", "value": 20})
    assert res["state"] == "refused"
    assert res["message"] == ("Channel: snr db: this chain has no Channel (Source, TX-PHY (802.11 a/n/ac), RX-PHY, "
                              "Compare): its knobs do not apply")
    res = live.control({"cmd": "set", "block": "mac", "param": "framing", "value": W.STD})
    assert res["state"] == "refused" and "this chain has no MAC TX" in res["message"]
    res = live.control({"cmd": "set", "block": "source", "param": "data", "value": "image"})
    assert res["state"] == "refused" and NO_MAC_MEDIA in res["message"]
    with pytest.raises(ValueError, match="no mac block"):
        Live(pathlib.Path(tmp_path) / "b", {"source": {"data": "image"}, "tx": {"packets": 2}}, chain=NO_MAC)


# -- the default and the image runs are unchanged -------------------------------------------------------------------
@pytest.mark.private   # needs the receiver model: skipped in a clone without it
def test_run_digests_unchanged(tmp_path):
    assert Live(tmp_path / "a", {"tx": {"packets": 3}}).run_digest()[:16] == "6b3cc3efd9e1c1b1"
    live = Live(tmp_path / "b")
    assert live.control({"cmd": "set", "block": "source", "param": "data", "value": "image"})["state"] == "ready"
    assert live.run_digest()[:16] == "c57791b8d78a9533"   # 27768aa: the image datagram is RFC 5737 192.0.2.x
