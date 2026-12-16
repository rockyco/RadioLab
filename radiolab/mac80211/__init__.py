# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""radiolab.mac80211: the IEEE 802.11 MAC as a pure model (numpy and the standard library; no I/O).

frames     Frame Control, Duration/ID, Addresses by To/From DS, Sequence Control, QoS Control, FCS; build and parse
           Data, QoS Data, Null, QoS Null, Ack, BlockAckReq and BlockAck (compressed bitmap)
encap      LLC/SNAP and the IPv4 + UDP datagram an MSDU carries
sequence   fragmentation and defragmentation, duplicate detection, the receive reordering buffer, the Block Ack
           scoreboard
aggregate  A-MSDU and A-MPDU (delimiters, padding, de-aggregation that skips a damaged delimiter)
ccmp       CCMP protection (optional: needs the 'cryptography' package)
timing     DCF/EDCA backoff and the NAV, for the 5 GHz OFDM PHY

Cross-validated byte for byte against MATLAB's WLAN Toolbox (tests/mac80211_matlab_xval.py; the replayed fixture is
tests/data/mac80211_matlab_frames.json).
"""
from . import aggregate, ccmp, encap, frames, sequence, timing  # noqa: F401
