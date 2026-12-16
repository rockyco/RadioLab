# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""A stand-in for the open-source reference receiver plugin (radiolab.backends.reference's contract), for the tests.

It decodes nothing: ``STUB_PLAN`` names a JSON file of the packets it reports, [{start, psdu_hex, format, mcs}],
which the test computes from the run it hands over. ``STUB_EXIT`` makes it fail with that exit code, and
``STUB_LOG`` names a file it appends each call's arguments to. Not a pytest file.
"""
import json
import os
import sys

ABOUT = {"receiver": "stub-rx", "author": "the tests", "licence": "AGPL-3.0", "source": "https://example.invalid/stub",
         "commit": "0123456789abcdef", "wrapper": "stub 0", "wrapper_licence": "AGPL-3.0"}


def main(argv):
    if os.environ.get("STUB_LOG"):
        with open(os.environ["STUB_LOG"], "a") as f:
            f.write(json.dumps(argv) + "\n")
    if argv[:1] == ["--about"]:
        print(json.dumps(ABOUT))
        return 0
    if os.environ.get("STUB_EXIT"):
        print("stub: told to fail", file=sys.stderr)
        return int(os.environ["STUB_EXIT"])
    if argv[:1] != ["DECODE"] or len(argv) < 2:
        print("usage: stub DECODE FILE.cfile [--rate R]", file=sys.stderr)
        return 2
    n = os.path.getsize(argv[1]) // 8                     # complex64 samples
    plan = json.load(open(os.environ["STUB_PLAN"])) if os.environ.get("STUB_PLAN") else []
    for p in plan:
        if p["start"] < n:                                # a packet past the end of the stream is never reported
            print(json.dumps({"start": p["start"], "psdu_hex": p["psdu_hex"], "fcs_ok": True,
                              "format": p.get("format"), "mcs": p.get("mcs")}))
    print(json.dumps({"done": True, "packets": len(plan), "seconds": 0.01}))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
