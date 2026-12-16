# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The request recipe sends a random payload per packet, as a real link does, and stays comparable."""
import zlib

from radiolab.demos import wifi_request as R
from radiolab.models.wifi import configs


def test_every_packet_has_its_own_random_payload_with_a_valid_fcs():
    req = {"case": R.case_id(configs.GRID[0]), "packets": 4, "snr_db": 30.0, "cfo_hz": 0.0, "seed": 500}
    cfg = R.case_cfg(req["case"])
    pays = R.request_payloads(req)
    assert len(set(pays)) == 4 and all(len(p) == configs.psdu_length(cfg) for p in pays)
    assert all(zlib.crc32(p[:-4]).to_bytes(4, "little") == p[-4:] for p in pays)
    assert pays == R.request_payloads(req)                                   # reproducible from the seed
    assert pays[1:] == R.request_payloads({**req, "seed": 501, "packets": 3})  # packet i is seed + i
    assert configs.mpdu_for(cfg) not in pays                                 # not the fixed per-case payload
    assert R.request_sha256(req) != R.request_sha256({**req, "seed": 600})
