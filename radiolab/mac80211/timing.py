# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""Channel access timing per band: DCF/EDCA backoff and the NAV, as event lists for a timeline view.

The interframe spaces are the PHY's (IEEE 802.11-2020 10.3.2.3; the values from the PHY characteristics tables,
Table 19-25 HT, Table 18-5 ERP, Table 17-21 OFDM): in the 2.4 GHz band aSIFSTime is 10 us and every OFDM frame ends
with a 6 us signal extension (no transmission), so a response starts 16 us after the frame's last sample; in the 5 GHz
band aSIFSTime is 16 us and there is no extension. Slot 9 us in both (2.4 GHz: the short slot, every station ERP or
HT; the long slot is 20 us). AIFS[AC] = SIFS + AIFSN[AC] x slot (DIFS is AIFSN 2), counted from the end of the frame's
TXTIME, which holds the extension. A frame's Duration counts SIFS + the response's TXTIME, so an Ack exchange's
Duration is the same in both bands (10 + 44 + 6 = 16 + 44 = 60 us at 6 Mb/s). The lab's band is BAND: the over-the-air
runs are on 2.4 GHz channel 6. The contention window starts at CWmin and
after each failed attempt becomes min(2 (CW + 1) - 1, CWmax); the backoff is a uniform draw from [0, CW] slots, counted
down only while the medium is idle after AIFS. A received frame's Duration (when its bit 15 is 0) sets the NAV of
every station that is not its receiver to the frame's end plus that many microseconds.
"""
from __future__ import annotations

import numpy as np

# per band: aSIFSTime, aSignalExtension, aSlotTime (short; the 2.4 GHz long slot is LONG_SLOT_US), all in us
BANDS = {"2.4GHz": {"sifs_us": 10, "signal_ext_us": 6, "slot_us": 9},
         "5GHz": {"sifs_us": 16, "signal_ext_us": 0, "slot_us": 9}}
BAND = "2.4GHz"          # the over-the-air runs: 2.4 GHz channel 6
LONG_SLOT_US = 20
SLOT_US = 9              # the same in both bands (BANDS[band]["slot_us"])
# aRxPHYStartDelay of the non-HT (OFDM / ERP-OFDM) PPDU a control response travels in: Table 17-21, Table 18-5
RX_PHY_START_DELAY_US = 20
# the OFDM PHY at 20 MHz: data bits per symbol by rate (Table 17-4), preamble, SIGNAL and symbol times (Table 17-5)
N_DBPS = {6: 24, 9: 36, 12: 48, 18: 72, 24: 96, 36: 144, 48: 192, 54: 216}
T_PREAMBLE_US, T_SIGNAL_US, T_SYM_US = 16, 4, 4
ACK_LEN = CTS_LEN = 14   # octets with the FCS (9.3.1.4, 9.3.1.3)
# the lab's BSSBasicRateSet: a control response goes at the highest basic rate not above the eliciting frame's
# (10.6.6.5); with {6} every Ack is at 6 Mb/s (MATLAB's netmod MAC picks the basic rate its data MCS maps to)
BASIC_RATES = (6,)
# EDCA defaults of a non-AP station: AIFSN, CWmin, CWmax per access category
EDCA = {"AC_BK": (7, 15, 1023), "AC_BE": (3, 15, 1023), "AC_VI": (2, 7, 15), "AC_VO": (2, 3, 7)}
DCF = (2, 15, 1023)
TID_AC = {1: "AC_BK", 2: "AC_BK", 0: "AC_BE", 3: "AC_BE", 4: "AC_VI", 5: "AC_VI", 6: "AC_VO", 7: "AC_VO"}


def ifs(band: str = BAND) -> dict:
    """{"band", "sifs_us", "signal_ext_us", "slot_us"} of ``band``; a band not in BANDS is refused by name."""
    if band not in BANDS:
        raise ValueError(f"band {band!r}: one of {', '.join(BANDS)}")
    return {"band": band, **BANDS[band]}


def sifs_us(band: str = BAND) -> int:
    return ifs(band)["sifs_us"]


def signal_ext_us(band: str = BAND) -> int:
    return ifs(band)["signal_ext_us"]


def response_gap_us(band: str = BAND) -> int:
    """From a frame's last sample to its response's first: the signal extension, then SIFS (16 us in both bands)."""
    return signal_ext_us(band) + sifs_us(band)


def aifs_us(aifsn: int, band: str = BAND) -> int:
    b = ifs(band)
    return b["sifs_us"] + aifsn * b["slot_us"]


def ifs_label(band: str = BAND) -> str:
    """The band's interframe values in words, for a table row or a timeline title."""
    b = ifs(band)
    ext = f" + signal extension {b['signal_ext_us']} us" if b["signal_ext_us"] else ""
    return f"{band.replace('GHz', ' GHz')}: SIFS {b['sifs_us']} us{ext}, slot {b['slot_us']} us"


def contention_window(retries: int, cwmin: int, cwmax: int) -> int:
    cw = cwmin
    for _ in range(retries):
        cw = min(2 * (cw + 1) - 1, cwmax)
    return cw


def access(attempts: list[dict], ac: str | None = "AC_BE", seed: int = 0, start_us: float = 0.0,
           busy: list[tuple[float, float]] = (), band: str = BAND) -> list[dict]:
    """The event list of one station sending ``attempts`` (each {"airtime_us": the frame's samples' duration, "ok":
    whether it is acknowledged}) in ``band``: for each attempt AIFS, the backoff slots (frozen while a ``busy``
    interval holds the medium), the frame (its signal extension after it, "ext_us"), and SIFS + Ack or the retry with a
    doubled window. Events: {"t_us", "event", ...}."""
    aifsn, cwmin, cwmax = EDCA[ac] if ac else DCF
    b = ifs(band)
    sifs, ext, slot, aifs = b["sifs_us"], b["signal_ext_us"], b["slot_us"], aifs_us(aifsn, band)
    rng = np.random.default_rng(seed)
    t, retries, out = float(start_us), 0, []
    busy = sorted(busy)

    def idle_until(t):
        for b0, b1 in busy:
            if b0 <= t < b1:
                return b1
        return t

    for k, a in enumerate(attempts):
        cw = contention_window(retries, cwmin, cwmax)
        slots = int(rng.integers(0, cw + 1))
        t = idle_until(t)
        out.append({"t_us": t, "event": "aifs", "us": aifs, "attempt": k})
        t += aifs
        out.append({"t_us": t, "event": "backoff", "slots": slots, "cw": cw, "attempt": k})
        left = slots
        while left:
            nt = idle_until(t)
            if nt != t:                                    # the medium went busy: freeze, then AIFS again
                out.append({"t_us": t, "event": "freeze", "left": left, "until_us": nt})
                t = nt + aifs
            t += slot
            left -= 1
        out.append({"t_us": t, "event": "tx", "airtime_us": a["airtime_us"], "ext_us": ext, "attempt": k,
                    "retry": retries})
        t += a["airtime_us"] + ext
        if a.get("ok", True):
            out.append({"t_us": t + sifs, "event": "ack", "attempt": k})
            t += sifs + a.get("ack_us", 0) + ext
            retries = 0
        else:
            out.append({"t_us": t, "event": "no ack", "attempt": k, "next_cw": contention_window(retries + 1, cwmin, cwmax)})
            retries += 1
    return out


def nav(frame: dict, end_us: float, own: str | None = None) -> dict | None:
    """The NAV a parsed frame (frames.parse) sets at a station whose address is ``own``: {"until_us", "duration"};
    None when the frame is addressed to it or its Duration/ID field holds an ID (bit 15 set)."""
    d = frame.get("duration", 0)
    if d & 0x8000 or (own is not None and frame.get("addr1") == own):
        return None
    return {"until_us": end_us + d, "duration": d}


def ofdm_airtime_us(octets: int, rate_mbps: int = 6) -> int:
    """A non-HT OFDM PPDU's duration on the air (17.4.3): TPREAMBLE + TSIGNAL + TSYM x NSYM, NSYM =
    ceil((16 + 8 x LENGTH + 6) / NDBPS); TXTIME is this plus the band's signal extension (Equation (18-1))."""
    if rate_mbps not in N_DBPS:
        raise ValueError(f"rate {rate_mbps} Mb/s: one of {', '.join(map(str, N_DBPS))}")
    return T_PREAMBLE_US + T_SIGNAL_US + T_SYM_US * -(-(16 + 8 * octets + 6) // N_DBPS[rate_mbps])


def txtime_us(octets: int, rate_mbps: int = 6, band: str = BAND) -> int:
    """TXTIME of a non-HT PPDU (17.4.3 at 5 GHz; ERP-OFDM, Equation (18-1), at 2.4 GHz: with the signal extension)."""
    return ofdm_airtime_us(octets, rate_mbps) + signal_ext_us(band)


def response_rate(eliciting_rate_mbps: float, basic: tuple = BASIC_RATES) -> int:
    """The rate of a control response (Ack, CTS) to a frame sent at ``eliciting_rate_mbps`` (its non-HT rate, or
    reference rate): the highest rate of ``basic`` not above it, else the lowest of ``basic`` (10.6.6.5)."""
    below = [r for r in basic if r <= eliciting_rate_mbps]
    return max(below) if below else min(basic)


def ack_airtime_us(rate_mbps: int = BASIC_RATES[0]) -> int:
    """An Ack's samples on the air at ``rate_mbps``: 44 us at 6 Mb/s (14 octets, 6 symbols)."""
    return ofdm_airtime_us(ACK_LEN, rate_mbps)


def ack_duration_us(ack_us: float | None = None, band: str = BAND) -> int:
    """The Duration field of a data frame acknowledged by an Ack of ``ack_us`` of samples (default: ack_airtime_us):
    SIFS + the Ack's TXTIME (its samples and the band's signal extension), rounded up to 1 us; 60 us for a 6 Mb/s Ack
    in both bands."""
    ack_us = ack_airtime_us() if ack_us is None else ack_us
    return int(np.ceil(sifs_us(band) + ack_us + signal_ext_us(band)))


def response_duration(eliciting_duration: int, response_octets: int = ACK_LEN, rate_mbps: int = BASIC_RATES[0],
                      band: str = BAND) -> int:
    """The Duration/ID of a control response (Ack, CTS, BlockAck; 9.2.5.7): the eliciting frame's Duration minus the
    time from the end of its PPDU to the end of the response's PPDU (SIFS + the response's TXTIME); 0 for an Ack
    to a last fragment or an unfragmented MSDU, whose Duration covered only that Ack. Never below 0; 0 when bit 15 is 1
    (9.2.4.2: the field is no duration, as a PS-Poll's AID)."""
    if int(eliciting_duration) & 0x8000:
        return 0
    return max(0, int(eliciting_duration) - sifs_us(band) - txtime_us(response_octets, rate_mbps, band))


def ack_timeout_us(band: str = BAND) -> int:
    """How long a sender waits for the Ack's PHY-RXSTART after its frame's PHY-TXEND (10.3.2.11): aSIFSTime +
    aSlotTime + aRxPHYStartDelay of the non-HT PPDU the Ack is in; 39 us at 2.4 GHz, 45 us at 5 GHz."""
    b = ifs(band)
    return b["sifs_us"] + b["slot_us"] + RX_PHY_START_DELAY_US


def exchange_durations(data_us: float, ack_us: float, band: str = BAND) -> dict:
    """The Duration fields of a data frame acknowledged by an Ack: the data's ack_duration_us, the Ack's 0."""
    return {"data": ack_duration_us(ack_us, band), "ack": 0}
