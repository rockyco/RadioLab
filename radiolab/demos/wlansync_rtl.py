# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The rtl backend of the Wi-Fi sync demo: one hosted-RTL request per run, its result rows checked and kept.

The request is the demo's own (``Wlansync.request``: captures, snr_db, cfo_hz, seed, start, packet), sent as is to the
origin's ``/api/run`` (product ``wlansync``); the answer is ``{session, result}`` with ``result`` = {rows, input_sha256,
passed, tolerance, tolerance_source {sha256, date}, rtl_label_public}. A result that is not in that form is refused,
never drawn. A refusal reads plainly (``REFUSED``): the page states it in the RTL views' place.

    client = Client(GatewayClient(origin, invitation)); client.activate(); client(request) -> dict
"""
from __future__ import annotations

import re
import time
import urllib.error

PRODUCT = "wlansync"
SHOWN = 400                     # samples_rtl / samples_model: L-STF, L-LTF and L-SIG of the output
ROW_KEYS = ("index", "status", "start_true", "packet_rtl", "packet_model", "cfo_true_hz", "cfo_rtl_hz",
            "coarse_cfo_rtl_hz", "cfo_model_hz", "delay_clocks", "err_db", "err_db_whole", "verdict_rtl",
            "verdict_math", "expected_status", "has_packet", "complete", "model_status", "model_status_text",
            "samples_rtl", "samples_model")
RESULT_KEYS = ("rows", "input_sha256", "passed", "tolerance", "tolerance_source", "rtl_label_public")
HEX64 = re.compile(r"[0-9a-f]{64}")
REFUSED = {"combination_not_offered": "the hosted RTL does not offer this setting: this SNR, CFO and packet position "
                                      "lie outside the cells its sweep covered",
           "wait_before_next_job": "the hosted RTL is still busy with the previous run; try again in a few seconds",
           "lease expired": "the evaluation lease has expired",
           "not activated": "the evaluation lease is not active",
           "unreachable": "the RTL server is not reachable",
           "another product": "the hosted RTL serves another product"}
UNREACHABLE = "unreachable"   # no answer at the origin (not listening yet, or down): a stated absence, retried


def plain(state: str) -> str:
    """The page's sentence for a client state ("refused: <code>", "lease expired", ...)."""
    code = state[len("refused: "):] if state.startswith("refused: ") else state
    return REFUSED.get(code, f"the hosted RTL refused the run ({code})")


def _samples(v) -> bool:
    return (isinstance(v, list) and len(v) == SHOWN and
            all(isinstance(p, list) and len(p) == 2 and all(isinstance(x, (int, float)) for x in p) for p in v))


def check(result: dict, captures: int) -> str | None:
    """None when ``result`` is in the public form for ``captures`` captures, else what is wrong."""
    if not isinstance(result, dict) or any(k not in result for k in RESULT_KEYS):
        return "the result lacks " + ", ".join(k for k in RESULT_KEYS if not isinstance(result, dict) or k not in result)
    if not (isinstance(result["input_sha256"], str) and HEX64.fullmatch(result["input_sha256"])):
        return "the result's input_sha256 is not a sha256"
    rows = result["rows"]
    if not isinstance(rows, list) or len(rows) != captures:
        return f"the result holds {len(rows) if isinstance(rows, list) else 'no'} rows for {captures} captures"
    for j, r in enumerate(rows):
        miss = [k for k in ROW_KEYS if k not in r]
        if miss:
            return f"row {j} lacks {', '.join(miss)}"
        if r["index"] != j:
            return f"row {j} carries index {r['index']}"
        if r["samples_rtl"] and not _samples(r["samples_rtl"]) or r["samples_model"] and not _samples(r["samples_model"]):
            return f"row {j}'s samples are not {SHOWN} [I, Q] pairs"
    return None


class Client:
    """A callable over a ``GatewayClient`` (radiolab.backends.rtl): (request) -> {state, plain, rows, input_sha256,
    passed, tolerance, tolerance_source, rtl_label_public, wall_s}; ``state`` "ok" or the client's refusal."""

    def __init__(self, gateway, retries: int = 3) -> None:
        self.gateway, self.retries, self.state = gateway, retries, "not activated"

    def activate(self) -> str:
        """The lease: "active", a refusal, "another product", or UNREACHABLE when nothing answers at the origin (a
        gateway that starts after the page is a stated absence, never a crash; the next rtl run tries again)."""
        try:
            self.gateway.activate()
            state = self.gateway.state
            if state == "active" and PRODUCT not in str(self.gateway.product()):
                state = "another product"
        except (urllib.error.URLError, ConnectionError, TimeoutError):
            state = UNREACHABLE
        self.state = state
        return state

    def __call__(self, req: dict) -> dict:
        empty = {"rows": [], "input_sha256": None, "passed": None, "tolerance": None, "tolerance_source": None,
                 "rtl_label_public": None, "wall_s": 0.0}
        if self.state == UNREACHABLE:          # retried on each rtl run until the gateway answers
            self.activate()
        state = self.state if self.state != "active" else self.gateway.state
        if state != "active":
            return {**empty, "state": state, "plain": plain(state)}
        t0 = time.monotonic()
        for i in range(self.retries + 1):
            try:
                status, payload, _ = self.gateway._call("POST", "/api/run", req)
            except (urllib.error.URLError, ConnectionError, TimeoutError):   # went away after activation
                self.state = UNREACHABLE
                return {**empty, "state": UNREACHABLE, "plain": plain(UNREACHABLE),
                        "wall_s": round(time.monotonic() - t0, 3)}
            if not (status == 429 and payload.get("error") == "wait_before_next_job") or i == self.retries:
                break
            time.sleep(self.gateway.spacing_s)
        wall = round(time.monotonic() - t0, 3)
        if status != 200:
            state = self.gateway._refused(status, payload)
            return {**empty, "state": state, "plain": plain(state), "wall_s": wall}
        result = payload.get("result")
        wrong = check(result, int(req["captures"]))
        if wrong:
            return {**empty, "state": "refused: unexpected result", "plain": f"the hosted RTL's answer was not "
                    f"drawn: {wrong}", "wall_s": wall}
        return {**{k: result[k] for k in RESULT_KEYS}, "state": "ok", "plain": None, "wall_s": wall}
