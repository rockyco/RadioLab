# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""Wi-Fi 802.11a/g/n/ac floating-point math models: the transmitter, the channel (multipath, CFO, AWGN,
level) with the receiver front end's 16-bit quantiser and the configuration grid. The receiver is not
here: it runs on AlgoSilicon's server (radiolab.models.private), and rx_code.json is its curated code.

    transmit(cfg, psdu) -> complex baseband at 20 MS/s     apply(x, snr_db=, cfo_hz=, seed=) -> x
    quantise(x) -> int16 (N, 2) [I, Q]                     words(iq) -> uint32 {Q16, I16}
    GRID, psdu_for(cfg) -> bytes

Exported by the AlgoSilicon harness (EXPORT.json names the source commit and every file's sha256).
"""
from .tx_model import transmit
from .channel import apply, quantise, words
from .configs import GRID, psdu_for, mpdu_for

__all__ = ['transmit', 'apply', 'quantise', 'words', 'GRID', 'psdu_for', 'mpdu_for']
