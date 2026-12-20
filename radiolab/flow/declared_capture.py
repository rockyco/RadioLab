# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The capture reader of the declared profile: board-kit's format (radiolab/io/kit_capture.py, vendored byte-identical).

``open_dir(path, declaration)`` is ``Declared.READER``: it reads every kit Collection under ``path`` (a directory, or
one ``.sigmf-collection``), one play each, and refuses, naming it, a Collection whose provenance design digest is not
the declaration's (R8) or whose point carries field names other than the declaration's (R6). The ``Captures`` it
returns lists the plays per basis and gives one packet's view messages (``messages``): each point's words decoded by
the declaration (fraction bits, scale, unit; events by their labels), drawn through the declared view params and the
view helpers of ``radiolab.flow.declared`` and ``radiolab.views.compute``. Nothing here names a point, a field or a
block: every id comes from the declaration, every word layout from the capture.

A spoiled or dropped packet, or a point the capture lacks, draws as could_not_run (a ``withheld`` message, its reason
stated), never as data. The compare view is the kit's own ``compare_within`` (each point against its ``<id>.ref``).

The open edition does not carry the kit's module (harness code): there ``AVAILABLE`` is False and the declared profile
states the absence ``NO_READER`` in every block's note, never a crash.
"""
from __future__ import annotations

import re
from pathlib import Path

import numpy as np

from ..views import compute, protocol
from . import declared as D

try:
    from ..io import kit_capture as KC
except ImportError:          # the open edition: the kit's format is harness code, not exported
    KC = None

AVAILABLE = KC is not None
NO_READER = "no capture reader in this edition"
BACKEND_BASIS = {"math": "model", "rtl": "rtl", "board": "board"}   # a backend opens the capture of that basis (R7)
PROTOCOL_BASIS = {"rtl": "RTL"}          # the kit's basis -> protocol.BASES; any other by its own name
COULD = "could not run"
NO_REF = "no reference declared for this row yet"
NO_PACKET = "no packet in this capture"        # the packet's provenance record is null (a noise capture)
PACKET_FOUND = "packet found"                  # a packet record's status 0: the design accepted it (packet_reason)
NO_WINDOW = "no search window recorded in this packet"   # a window correlation with no window
# a compare view where no point of the capture has a reference stream: what compare is for, and why nothing is here
NO_REF_STREAMS = "nothing to compare on a model replay: no reference recording comes with these captures"
NO_REF_HERE = "no reference stream for this view's points in these captures"
MISSING = object()                         # a provenance path's key or index that is not there (a null is None)
_EXPR = re.compile(r"\s*([A-Za-z_][A-Za-z0-9_]*)\s*-\s*([A-Za-z_][A-Za-z0-9_]*)\s*")
_DOTTED = re.compile(r"[A-Za-z0-9_]+(?:\[\w+\])?(?:\.[A-Za-z0-9_]+(?:\[\w+\])?)*")
_PATH = re.compile(r"provenance\s+([A-Za-z0-9_]+(?:\[\w+\])?(?:\.[A-Za-z0-9_]+(?:\[\w+\])?)*)")


LTF_TONES = np.array([1, 1, -1, -1, 1, 1, -1, 1, -1, 1, 1, 1, 1, 1, 1, -1, -1, 1, 1, -1, 1, -1, 1, 1, 1, 1, 0,
                      1, -1, -1, 1, 1, -1, 1, -1, 1, -1, -1, -1, -1, -1, 1, 1, -1, -1, 1, -1, 1, -1, 1, 1, 1, 1])


def long_training_field() -> np.ndarray:
    """The L-LTF (IEEE 802.11 17.3.3): its 52 tones (k = -26..26) to 64 samples, GI2 (32) then two symbols: 160."""
    spec = np.zeros(64, complex)
    spec[np.arange(-26, 27) % 64] = LTF_TONES
    x = np.fft.ifft(spec)
    return np.concatenate([x[32:], x, x])


TEMPLATE = {"long_training_field": long_training_field}


class Refused(ValueError):
    """A capture the declared profile may not draw; the message names it."""


def protocol_basis(kit_basis: str) -> str:
    return PROTOCOL_BASIS.get(kit_basis, kit_basis)


def open_dir(path, declaration: dict) -> "Captures":
    """``Declared.READER``: every kit Collection under ``path``, checked against ``declaration``."""
    if not AVAILABLE:
        raise Refused(NO_READER)
    return Captures(Path(path), declaration)


# -- the declaration's meaning of a word ---------------------------------------------------------------------------
def _scaled(raw: int, fd: dict):
    f, scale = int(fd.get("f", 0)), fd.get("scale")
    if f == 0 and scale is None:
        return int(raw)
    return float(raw) * 2.0 ** -f * float(1.0 if scale is None else scale)


def _src_dtype(decl: dict, point: dict) -> str | None:
    """The dtype of the port a point taps (its 'port', or its edge's source)."""
    port = point.get("port") or (point.get("edge") or "").split("->")[0].strip()
    block, _, name = port.partition(".")
    kind = next((b["kind"] for b in decl["blocks"] if b["name"] == block), None)
    k = next((k for k in decl["kinds"] if k["name"] == kind), {})
    for side in ("outputs", "inputs"):
        for p in k.get(side, []):
            if p["name"] == name:
                return p["dtype"]
    return None


class Captures:
    """The plays of one capture directory, by basis: {basis: {play: kit capture}} (kit_capture.read's form)."""

    def __init__(self, root: Path, decl: dict) -> None:
        self.decl, self.root = decl, root
        self.points = {p["id"]: p for p in decl["points"]}
        files = [root] if root.is_file() else sorted(root.rglob("*.sigmf-collection")) if root.is_dir() else []
        if not files:
            raise Refused(f"{root}: holds no kit Collection (*.sigmf-collection)")
        self.plays: dict[str, dict[str, dict]] = {}
        want = decl["design"]["digest"]
        for f in files:
            try:
                cap = KC.read(f)
            except KC.CaptureRefused as e:
                raise Refused(str(e)) from None
            got = (cap.get("provenance") or {}).get("design")
            if got != want:
                raise Refused(f"{f}: the capture is of design {got}, this chain of {want}: refused (R8)")
            for pid, rec in cap["points"].items():
                mine = self.points.get(pid)
                if mine is None:
                    continue                      # a point the declaration does not draw: read, never shown
                theirs = [x["name"] for x in rec["point"]["fields"]]
                ours = [x["name"] for x in mine.get("fields", [])]
                if sorted(theirs) != sorted(ours):
                    raise Refused(f"{f}: point {pid} carries fields {theirs}, the declaration {ours}: refused (R6)")
            self.plays.setdefault(cap["basis"], {})[cap["play"]] = cap
        self._flags: dict = {}

    # -- what a knob offers ------------------------------------------------------------------------------------------
    def bases(self) -> list[str]:
        return sorted(self.plays)

    def names(self, basis: str | None = None) -> list[str]:
        """The play names (of ``basis``, or of every basis), in file order."""
        out: list[str] = []
        for b in ([basis] if basis else self.bases()):
            out += [p for p in self.plays.get(b, {}) if p not in out]
        return out

    def get(self, play: str, basis: str) -> dict | None:
        return self.plays.get(basis, {}).get(play)

    def label(self, play: str, basis: str) -> tuple[str | None, str | None]:
        """(title, summary) a visitor reads a play by: its Collection's provenance stimulus 'title' and 'summary'
        where the capture carries them (each a non-empty string), else None."""
        stim = ((self.get(play, basis) or {}).get("provenance") or {}).get("stimulus")
        stim = stim if isinstance(stim, dict) else {}
        said = [stim.get(k) for k in ("title", "summary")]
        return tuple(v.strip() if isinstance(v, str) and v.strip() else None for v in said)

    def packet_title(self, play: str, basis: str, n: int) -> str | None:
        """Packet ``n``'s provenance title (its stimulus.packets[n].title, a non-empty string), else None."""
        stim = ((self.get(play, basis) or {}).get("provenance") or {}).get("stimulus")
        pk = stim.get("packets") if isinstance(stim, dict) else None
        rec = pk[n] if isinstance(pk, list) and 0 <= n < len(pk) else None
        t = rec.get("title") if isinstance(rec, dict) else None
        return t.strip() if isinstance(t, str) and t.strip() else None

    def packets(self, play: str, basis: str) -> list[int]:
        """The packet numbers of a play: every number any point captured, spoiled or dropped."""
        cap = self.get(play, basis)
        if cap is None:
            return []
        out: set[int] = set()
        for rec in cap["points"].values():
            out |= set(rec["packets"]) | set(rec["dropped"]) | set(rec["spoiled"])
        return sorted(out)

    # -- one point, one packet -----------------------------------------------------------------------------------------
    def _absent(self, cap: dict, pid: str, n: int) -> str | None:
        """Why point ``pid`` of packet ``n`` cannot draw (None: it can)."""
        rec, said = cap["points"].get(pid), D.point_words(self.decl, pid)   # a point in words, never its id
        if rec is None:
            return f"{COULD}: the capture does not carry {said}"
        if n in rec["dropped"]:
            return f"{COULD}: packet {n} was dropped at {said}"
        if n in rec["spoiled"]:
            return f"{COULD}: packet {n} is spoiled at {said}"
        if n not in rec["packets"]:
            return f"{COULD}: packet {n} is not in {said}"
        return None

    def _words(self, rec: dict, pid: str, n: int) -> list:
        """Packet ``n``'s words at samples point ``pid``: those whose 'where' field (draft 6) is in its list, or all."""
        words = rec["packets"].get(n, [])
        wh = self.points[pid].get("where")
        if not wh:
            return words
        fd = next(x for x in self.points[pid]["fields"] if x["name"] == wh["field"])
        bits = next(x for x in rec["point"]["fields"] if x["name"] == wh["field"])
        return [w for w in words if _scaled(KC.value(w, bits), fd) in wh["in"]]

    def samples(self, rec: dict, pid: str, n: int) -> np.ndarray:
        """A samples point's packet as numbers: complex from its first two declared fields when its port is c64."""
        decl_fields = self.points[pid]["fields"]
        by = {x["name"]: x for x in rec["point"]["fields"]}
        words = self._words(rec, pid, n)
        cols = [np.array([_scaled(KC.value(w, by[fd["name"]]), fd) for w in words], dtype=np.float64)
                for fd in decl_fields[:2]]
        if _src_dtype(self.decl, self.points[pid]) == "c64" and len(cols) == 2:
            return cols[0] + 1j * cols[1]
        return cols[0]

    def events(self, rec: dict, pid: str, n: int) -> list[dict]:
        """An event point's packet: per word {field: value} of the fields its selector's value carries, and 'label'."""
        p, decl = rec["point"], self.points[pid]
        by = {x["name"]: x for x in p["fields"]}
        labels = {int(x["value"]): x["label"] for x in decl.get("labels", [])}
        carried = p.get("carried")
        sel = by[carried["field"]] if carried else p["fields"][0]
        out = []
        for w in rec["packets"].get(n, []):
            s = KC.value(w, sel)
            names = (carried or {}).get("by_value", {}).get(str(s)) if carried else None
            ev = {fd["name"]: _scaled(KC.value(w, by[fd["name"]]), fd) for fd in decl["fields"]
                  if names is None or fd["name"] in names}
            for fd in decl["fields"]:                   # by_kind (draft 7): a kind-only word's declared value
                if fd["name"] not in ev:
                    ev.update({fd["name"]: e["value"] for e in fd.get("by_kind", []) if e["kind"] == s})
            if s in labels:
                ev["label"] = labels[s]
            out.append(ev)
        return out

    def field(self, cap: dict, ref: dict | None, n: int, of_label_field: tuple):
        """The ``field`` of the first event of point ``of`` in packet ``n`` labelled ``label`` (any label when None)
        that carries it; ``ref`` true reads the point's reference stream."""
        of, label, fld = of_label_field
        rec = (cap["points"].get(of) or {})
        rec = rec.get("reference") if ref else rec
        if not rec or n not in rec.get("packets", {}):
            return None
        for ev in self.events(rec, of, n):
            if fld in ev and (label is None or ev.get("label") == label):
                return ev[fld]
        return None

    # -- a provenance path: 'stimulus.packets[n].cfo_hz', or prose naming 'provenance <path>' --------------------------
    @staticmethod
    def path_of(per: str) -> str | None:
        if _DOTTED.fullmatch(per.strip()):
            return per.strip()
        m = _PATH.search(per)
        return m.group(1) if m else None

    @staticmethod
    def resolve(cap: dict, path: str, n: int) -> tuple:
        """(value, the last indexed record, its list) of ``path`` under the Collection's provenance; the value is
        MISSING when a key or an index of the path is not there (a null that is there is None)."""
        obj, record, parent = cap.get("provenance"), None, None
        for tok in path.split("."):
            name, _, idx = tok.partition("[")
            obj = obj.get(name, MISSING) if isinstance(obj, dict) else MISSING
            if obj is None:                       # a null that is there ends the path: its value is null
                break
            if idx and obj is not MISSING:
                parent = obj
                i = n if idx.rstrip("]") == "n" else int(idx.rstrip("]"))
                obj = obj[i] if isinstance(obj, list) and 0 <= i < len(obj) else MISSING
                obj = None if Captures.bare(obj) else obj  # a record of nothing but its title is a null packet
                record = obj if obj is not MISSING else None
            if obj is MISSING or obj is None:
                break
        return obj, record, parent

    def reference(self, cap: dict, r: dict, n: int) -> tuple:
        """(reference or None, why) of an estimates row: its 'per' path, less its point's field 'less'."""
        ref = r.get("reference")
        if not isinstance(ref, dict):
            return None, NO_REF
        path = self.path_of(ref["per"]) or ref["per"]
        v = self.resolve(cap, path, n)[0]
        if not isinstance(v, (int, float)) or isinstance(v, bool):
            how = "does not resolve" if v is MISSING else f"is {v!r}, not a number,"
            return None, f"{COULD}: {path} {how} in the capture's provenance for packet {n}"
        if ref.get("less") is None:
            return v, None
        less = self.field(cap, None, n, (r.get("of"), r.get("label"), ref["less"]))
        if not isinstance(less, (int, float)):
            return None, f"the design gave no {str(ref['less']).replace('_', ' ')} for packet {n}"   # never a point id or a word label
        return v - less, None

    # -- the per-packet tolerance (a declared source naming a provenance path) ---------------------------------------
    @staticmethod
    def tolerance(cap: dict, t, n: int) -> tuple:
        """(number or None, why or None) of a per-capture tolerance declared as a string or {per, leg, ...} whose
        'per' names a path under the Collection's provenance, '[n]' the packet."""
        per = t.get("per", "") if isinstance(t, dict) else str(t)
        path = Captures.path_of(per)
        if path is None:
            return None, None
        obj, record, parent = Captures.resolve(cap, path, n)
        if isinstance(t, dict) and t.get("leg") is not None and isinstance(obj, dict):
            obj = obj.get(t["leg"])
        if isinstance(obj, (int, float)) and not isinstance(obj, bool):
            return float(obj), None
        if obj is None and isinstance(record, dict):  # null for this packet: the why names what its record says
            leg = t.get("leg") if isinstance(t, dict) else None
            got = lambda m: Captures.resolve(cap, path, m)[0]  # noqa: E731
            bound = {r.get("channel") for m, r in enumerate(parent or []) if isinstance(r, dict)
                     and Captures._number(got(m).get(leg) if leg is not None and isinstance(got(m), dict) else got(m))}
            ch = record.get("channel")
            if ch is not None:
                tail = f"; the bound is {str(next(iter(bound))).upper()}'s" if len(bound) == 1 and ch not in bound else ""
                return None, f"no tolerance for channel {ch}{tail}"
            return None, record.get("could_not_run") or f"{path} is null in the capture's provenance for packet {n}"
        if obj is MISSING and per.strip() == path:    # a bare path (draft 4) not there: the why names it
            return None, f"{COULD}: {path} does not resolve in the capture's provenance for packet {n}"
        if not isinstance(record, dict):
            return None, "no stimulus record for this packet"
        if record.get("snr_db") is None:
            return None, "no SNR record"
        bound = {r.get("channel") for r in parent or [] if isinstance(r, dict) and r.get("tolerance_hz")}
        if record.get("channel") not in bound and len(bound) == 1:
            return None, f"the bound is {str(next(iter(bound))).upper()}'s"
        return None, record.get("could_not_run") or "no tolerance in the provenance for this packet"

    @staticmethod
    def _number(v) -> bool:
        return isinstance(v, (int, float)) and not isinstance(v, bool)

    @staticmethod
    def packet_record(cap: dict, path: str | None, n: int):
        """The record the first indexed token of ``path`` gives for packet ``n``: a dict, None (a null packet: no
        packet in this capture) or MISSING (no path, no such key or entry)."""
        obj = cap.get("provenance")
        for tok in (path or "").split(".") if path else []:
            name, _, idx = tok.partition("[")
            obj = obj.get(name, MISSING) if isinstance(obj, dict) else MISSING
            if obj is MISSING or obj is None:
                return MISSING
            if idx:
                i = n if idx.rstrip("]") == "n" else int(idx.rstrip("]"))
                rec = obj[i] if isinstance(obj, list) and 0 <= i < len(obj) else MISSING
                return None if Captures.bare(rec) else rec
        return MISSING

    @staticmethod
    def bare(rec) -> bool:
        """A packet record that carries nothing but its 'title' (a noise capture's provenance): read as null."""
        return isinstance(rec, dict) and bool(rec) and set(rec) <= {"title"}

    def packet_reason(self, cap: dict, n: int) -> str | None:
        """Why packet ``n`` has nothing a block can draw, by the packet's own provenance record (visitor review 4,
        finding 2): a null record (a noise capture) reads NO_PACKET; a record with a non-zero 'status' reads its own
        'title' (the stimulus names what the packet is: "refused by design: the packet starts before the capture");
        else None, and the block says its own words. No block borrows another's."""
        rec = self.stimulus_packet(cap, n)
        if self.bare(rec) or self.null_packet(cap, n):
            return NO_PACKET
        st, title = (rec.get("status"), rec.get("title")) if isinstance(rec, dict) else (None, None)
        refused = isinstance(st, (int, float)) and not isinstance(st, bool) and st != 0
        return title.strip() if refused and isinstance(title, str) and title.strip() else None

    def stimulus_packet(self, cap: dict, n: int):
        """Packet ``n``'s provenance record in the capture's stimulus, else None."""
        stim = ((self.get(cap["play"], cap["basis"]) or {}).get("provenance") or {}).get("stimulus")
        pk = stim.get("packets") if isinstance(stim, dict) else None
        return pk[n] if isinstance(pk, list) and 0 <= n < len(pk) else None

    def null_packet(self, cap: dict, n: int) -> bool:
        """Packet ``n``'s provenance record is null (no packet in this capture), as any declared estimates row's
        record path reads it."""
        rows = [r for vs in self.decl.get("views", {}).values() for r in (vs.get("estimates") or {}).get("rows", [])]
        return any(self._row_record(cap, r, n) is None for r in rows)

    def _row_record(self, cap: dict, r: dict, n: int):
        """The packet record of an estimates row, by its reference's path, else its tolerance's."""
        for src in (r.get("reference"), r.get("tolerance")):
            per = src.get("per") if isinstance(src, dict) else src if isinstance(src, str) else None
            rk = self.packet_record(cap, self.path_of(per), n) if per else MISSING
            if rk is not MISSING:
                return rk
        return MISSING

    @staticmethod
    def _row_fields(r: dict) -> list:
        m = _EXPR.fullmatch(str(r.get("expr") or ""))
        return [r["field"]] if r.get("field") else list(m.groups()) if m else []

    def _free_fields(self, of: str) -> list:
        """The fields of point ``of`` that a declared estimates row reads from any word (a row with no label)."""
        rows = [r for vs in self.decl.get("views", {}).values() for r in (vs.get("estimates") or {}).get("rows", [])]
        return [r["field"] for r in rows if r.get("of") == of and r.get("label") is None and r.get("field")]

    def field_words(self, ref: dict) -> str:
        """A point field in plain words (visitor review 3, item 2: a stated absence never names a point or a field):
        the name the declaration gives the same point's field (an estimates row, a marker or peak 'name'), else the
        point's role in words."""
        for vs in self.decl.get("views", {}).values():
            for vp in vs.values():
                if not isinstance(vp, dict):
                    continue
                for r in vp.get("rows", []) or []:
                    if r.get("of") == ref.get("of") and r.get("field") == ref.get("field") and r.get("name"):
                        return r["name"]
                for k in ("marker", "peak"):
                    m = vp.get(k)
                    if isinstance(m, dict) and m.get("of") == ref.get("of") and m.get("field") == ref.get("field") \
                            and m.get("name"):
                        return m["name"]
        return "estimate from the design"

    def word_said(self, cap: dict, of: str | None, label: str | None, n: int, fallback: bool = True) -> str | None:
        """What point ``of`` carries in packet ``n`` in place of a ``label`` word: the first other word's fields that
        declare 'values' (their labels), else the fields label-free rows read (name and value), else (``fallback``)
        its label ("a none word": the reader's own term, never said beside a stated absence)."""
        rec = cap["points"].get(of) if isinstance(of, str) else None
        if rec is None or n not in rec["packets"] or label is None:
            return None
        ev = next((e for e in self.events(rec, of, n) if e.get("label") != label), None)
        if ev is None:
            return None
        fds = self.points[of].get("fields", [])
        said = [lab for f in fds if f["name"] in ev and f["name"] != "label"
                and (lab := {x["value"]: x["label"] for x in f.get("values", [])}.get(ev[f["name"]]))]
        if said:
            return "; ".join(said)
        free = [k for k in self._free_fields(of) if k in ev]
        if free:
            return ", ".join(f"{k} {ev[k]}" for k in free)
        return f"a {ev.get('label') or 'word'} word" if fallback else None

    # -- the kit's comparison, one packet -----------------------------------------------------------------------------
    def compared(self, cap: dict, n: int, order: list) -> dict:
        """compare_within over packet ``n`` alone: each point against its own reference stream."""
        def one(rec):
            return {**rec, "packets": {n: rec["packets"][n]} if n in rec["packets"] else {},
                    "spoiled": [x for x in rec["spoiled"] if x == n], "dropped": [x for x in rec["dropped"] if x == n]}
        sub = {"points": {pid: {**one(r), **({"reference": one(r["reference"])} if "reference" in r else {})}
                          for pid, r in cap["points"].items()}}
        return KC.compare_within(sub, order)

    def tile(self, cap: dict, n: int, order: list) -> dict:
        res = self.compared(cap, n, order)
        status = {"pass": "ok", "fail": "fail"}.get(res["verdict"], "unavailable")
        said = lambda pid: D.point_words(self.decl, pid)  # noqa: E731   a point in words, never its id
        parts = [f"{said(pid)} {v['verdict']}" + (f" ({v['why']})" if v.get("why") else "")
                 for pid, v in res["points"].items()]
        tile = {"index": n, "status": status, "label": f"packet {n}: " + "; ".join(parts)}
        if res.get("first"):
            f = res["first"]
            tile["label"] += (f"; first difference at {said(f['point'])} word {f['word']} field {f['field']}: "
                              f"{f['reference']} against {f['observed']}")
        if status == "unavailable":
            whys = sorted({v.get("why") or COULD for v in res["points"].values()})
            tile["why"] = "; ".join(whys) if whys else "no point to compare"
        return tile

    def flagged(self, play: str, basis: str, n: int, order: list) -> tuple[int, int]:
        """(packets failing compare, packets run) over packets up to ``n`` of the play."""
        cap, pk = self.get(play, basis), self.packets(play, basis)
        upto = [m for m in pk if m <= n]
        key = (play, basis, tuple(order))
        seen = self._flags.setdefault(key, {})
        for m in upto:
            if m not in seen:
                seen[m] = self.compared(cap, m, order)["verdict"] == "fail"
        return sum(seen[m] for m in upto), len(upto)

    # -- the view messages of one packet ------------------------------------------------------------------------------
    def messages(self, play: str, basis: str, n: int, params: dict, shown) -> list[tuple]:
        """The view messages of packet ``n`` of ``play`` under ``basis`` (the kit's), for each block's views
        ``shown(block)`` with their declared ``params`` {block: {view: params}}."""
        cap = self.get(play, basis)
        if cap is None:
            return []
        pb, out = protocol_basis(cap["basis"]), []
        for b in self.decl["blocks"]:
            for view in shown(b["name"]):
                vp = params.get(b["name"], {}).get(view, {})
                base = {"block": b["name"], "packet": n, "basis": pb, "t": n}
                why = next((w for pid in sorted(D.view_points(vp)) if (w := self._absent(cap, pid, n))), None)
                if not D.view_points(vp):
                    why = f"{COULD}: the declaration gives this view no point"
                if why:
                    out.append((view, {**base, "withheld": why}, None))
                    continue
                out += self._view(view, vp, cap, n, base)
        # a record's text never names a file; and the point a view reads stays on the server (the page reads none)
        return [(v, D.unpathed({k: x for k, x in h.items() if k != "of"}), body) for v, h, body in out]

    def _view(self, view: str, vp: dict, cap: dict, n: int, base: dict) -> list[tuple]:
        def msg(arr, **extra):
            arr = np.ascontiguousarray(arr, dtype=np.float32)
            return (view, {**base, "dtype": "f32", "shape": list(arr.shape), **extra}, arr.tobytes())
        vp = D.marker_read(self.decl, vp)        # a marker's undeclared label is its word, not a filter (N6)
        of = vp.get("of")
        rec = cap["points"].get(of) if isinstance(of, str) else None
        if view == "envelope":
            x = self.samples(rec, of, n)
            env, red = compute.envelope(x)
            mk = vp.get("marker") if isinstance(vp.get("marker"), dict) else None   # draft 7: correlation's form
            at = self.field(cap, None, n, (mk["of"], mk.get("label"), mk.get("field"))) if mk else None
            marks = D.envelope_marks(vp, at=int(at) if isinstance(at, (int, float)) else None, drawn=int(x.size),
                                     decl=self.decl)
            return [msg(env, **red, **marks, label=f"envelope of {D.point_words(self.decl, of, base['block'])}",
                       point=of)]
        if view == "spectrum":
            return [msg(compute.spectrum(self.samples(rec, of, n)), series="out")]
        if view == "constellation":
            return [msg(compute.decimate_constellation(self.samples(rec, of, n)))]
        if view == "correlation":
            return self._correlation(vp, cap, rec, of, n, msg)
        if view == "decision":
            return self._decision(vp, cap, n, msg, base)
        if view == "estimates":
            return [(view, {**base, **self._estimates(vp, cap, n),
                            **({"title": vp["title"]} if vp.get("title") else {})}, None)]
        if view == "tiles":
            base = {**base, "title": vp.get("title") or D.TILES_TITLE}
            order = of if isinstance(of, list) else [of]
            if not any("reference" in (cap["points"].get(p) or {}) for p in order):   # the profile's own absence
                none = not any("reference" in (r or {}) for r in cap["points"].values())
                return [(view, {**base, "withheld": NO_REF_STREAMS if none else NO_REF_HERE, "absent": True}, None)]
            h = {**base, "tile": self.tile(cap, n, order)}
            if isinstance(vp.get("rate"), dict):
                h.update(D.tiles_rate(vp, *self.flagged(cap["play"], cap["basis"], n, order)))
            return [(view, h, None)]
        return [(view, {**base, "withheld": f"{COULD}: no drawing of the view {view} from a capture"}, None)]

    def _decision(self, vp, cap, n, msg, base) -> list[tuple]:
        """A passthrough block's marks (its trigger, its per-sample decision) over its upstream block's panel: the
        page draws them on that panel's data; this message never carries a copy of it (0d2)."""
        mk = vp.get("marker") if isinstance(vp.get("marker"), dict) else None
        at = self.field(cap, None, n, (mk["of"], mk.get("label"), mk.get("field"))) if mk else None
        at = int(at) if isinstance(at, (int, float)) else None
        frame = {**vp, "of": mk.get("frame") if mk else None}
        said = {"over": vp["over"], "label": f"{base['block']}: marks on {vp['over']}'s samples"}
        why = self.packet_reason(cap, n) if mk and at is None else None   # a noise or refused packet: its own words
        flags = self._flag(frame, cap, n, msg, at=at, why=why)
        if flags:
            v, h, body = flags[0]
            return [(v, {**h, **said}, body)]
        return [("decision", {**base, **D.decision_header(frame, at=at, decl=self.decl, why=why), **said}, None)]

    def _lltf(self, vp, cap, rec, of, n, msg) -> list[tuple]:
        """lltf_xcorr (draft 8): |correlation|^2 of the design's search window (its 'sample' events), derotated by
        its declared estimate, with the declared template; the peak marker is the declared field plus 'plus', in
        the window's frame. Computed here from the design's points."""
        ev = self.table(rec, of, n) if rec is not None else []
        x = np.array([e["real"] + 1j * e["imag"] for e in ev if e.get("label") == "sample" and "real" in e])
        t = TEMPLATE[vp["template"]]()
        head = lambda: {k: v for k, v in msg(np.zeros(0))[1].items() if k not in ("dtype", "shape")}  # noqa: E731
        why = self.packet_reason(cap, n)
        if x.size < t.size:      # no search window in this packet: the packet's own reason, else the block's words
            return [("correlation", {**head(), "withheld": why or NO_WINDOW, "absent": True}, None)]
        d, fs = vp.get("derotate"), self.decl["design"].get("sample_rate_hz")
        if d:
            f = self.field(cap, None, n, (d["of"], d.get("label"), d["field"]))
            if not isinstance(f, (int, float)) or not fs:   # no estimate in this packet: its record's word, absent
                st = self.word_said(cap, d["of"], d.get("label"), n, fallback=False)
                return [("correlation", {**head(), "withheld": why or f"no {self.field_words(d)} in this packet"
                                         + (f" ({st})" if st else ""), "absent": True}, None)]
            x = x * np.exp(-2j * np.pi * float(f) * np.arange(x.size) / float(fs))
        arr = np.abs(np.correlate(x, t, mode="valid")) ** 2
        pk = vp.get("peak")
        at = None
        if pk:
            v = self.field(cap, None, n, (pk["of"], pk.get("label"), pk["field"]))
            at = int(v) + int(pk.get("plus", 0)) if isinstance(v, (int, float)) else None
        hv = {k: x for k, x in vp.items() if k not in ("marker", "peak", "derotate", "template")}
        if pk:
            hv["marker"] = {"of": pk["of"], "field": pk["field"], "frame": of, "name": pk.get("name") or pk["field"]}
        hdr = D.correlation_header(hv, at=at, drawn=int(arr.size), decl=self.decl)
        hdr["source"] = "computed from the design's points: " + (vp.get("source") or "its search window")
        return [msg(arr, **hdr)]

    def _correlation(self, vp, cap, rec, of, n, msg) -> list[tuple]:
        if vp.get("series") == "lltf_xcorr" and vp.get("template") in TEMPLATE:
            return self._lltf(vp, cap, rec, of, n, msg)
        base_of = lambda m: {k: v for k, v in m(np.zeros(0))[1].items() if k not in ("dtype", "shape")}  # noqa: E731
        mk = vp.get("marker") if isinstance(vp.get("marker"), dict) else None
        key = (mk["of"], mk.get("label"), mk.get("field")) if mk else None
        at = self.field(cap, None, n, key) if mk else None
        ref_at = self.field(cap, True, n, key) if mk else None
        at = int(at) if isinstance(at, (int, float)) else None
        ref_at = int(ref_at) if isinstance(ref_at, (int, float)) else None
        x = self.samples(rec, of, n)
        series = vp.get("series", "metric")
        w = vp.get("window")
        need = (int(w[1]) - int(w[0]) if isinstance(w, list) and len(w) == 2 else int(w) if isinstance(w, int) else 0)
        if x.size < max(2, need):                 # a degenerate trace: the stated absence, never a few samples
            why = self.packet_reason(cap, n)      # a noise or refused packet: the packet's own reason
            st = self.word_said(cap, mk["of"], mk.get("label"), n, fallback=False) if mk and not why else None
            return [("correlation", {**base_of(msg), "withheld": why or D.NO_ALIGNED + (f" ({st})" if st else ""),
                                     "absent": True}, None)]   # a stated absence (draft 6), not a backend's withholding
        if series == "lstf_metric":
            arr = compute.lstf_autocorr(x, lag=int(vp.get("lag", 16)), window=int(vp.get("window", 48)),
                                        norm=vp.get("norm", "geometric"))
            hdr = D.correlation_header(vp, at=at, drawn=int(np.size(arr)), decl=self.decl)
            if vp.get("source"):                 # the declared sentence of where the core's series comes from
                hdr["source"] = vp["source"]
            return [msg(arr, **hdr)] + \
                self._flag(vp, cap, n, msg, at=at, drawn=int(np.size(arr)))
        if series == "lltf_xcorr":
            return [("correlation", {**msg(np.zeros(0))[1], "withheld": f"{COULD}: no L-LTF reference declared"},
                     None)]
        a, z = (int(w[0]), int(w[1])) if isinstance(w, list) and len(w) == 2 else (0, x.size)
        y = np.abs(x[a:z])
        out = [msg(y, **D.correlation_header(vp, at=at, ref_at=ref_at, drawn=y.size, decl=self.decl))]
        ref = rec.get("reference")
        if ref is not None and n in ref["packets"]:
            yr = np.abs(self.samples(ref, of, n)[a:z])
            out.append(msg(yr, **D.correlation_header(vp, at=at, ref_at=ref_at, series=f"{series}_ref", decl=self.decl,
                                                      drawn=y.size)))
        return out + self._flag(vp, cap, n, msg, at=at, ref_at=ref_at, drawn=y.size)

    def table(self, rec: dict, pid: str, n: int) -> list[dict]:
        """Per word of packet ``n`` at point ``pid``, its declared fields decoded (an events point's: ``events``)."""
        if self.points[pid].get("form") == "events":
            return self.events(rec, pid, n)
        by = {x["name"]: x for x in rec["point"]["fields"]}
        return [{fd["name"]: _scaled(KC.value(w, by[fd["name"]]), fd) for fd in self.points[pid]["fields"]}
                for w in self._words(rec, pid, n)]

    def _flag(self, vp: dict, cap: dict, n: int, msg, **marks) -> list[tuple]:
        """The view's 'flag' series: its field per word where its 'where' field is in the list, NaN (a gap) elsewhere;
        none when the view declares no flag or its point has no packet ``n``."""
        fl = vp.get("flag") if isinstance(vp.get("flag"), dict) else None
        if fl is None or self._absent(cap, fl["of"], n):
            return []
        fl = D.flag_read(self.decl, fl)          # an undeclared label is the series' word, never an event filter
        wh, lab = fl.get("where"), fl.get("label")
        keep = lambda r: ((lab is None or r.get("label") == lab)  # noqa: E731
                          and (wh is None or r.get(wh["field"]) in wh["in"]))
        arr = [float(r[fl["field"]]) if keep(r) and fl["field"] in r else np.nan
               for r in self.table(cap["points"][fl["of"]], fl["of"], n)]
        arr = arr[int(fl.get("lag") or 0):]   # the bit at flag sample k belongs to the series index k - lag
        hdr = (D.correlation_header(vp, series="flag", decl=self.decl, **marks) if "drawn" in marks   # its own panel
               else D.decision_header(vp, series="flag", decl=self.decl, at=marks.get("at"),
                                      why=marks.get("why")))   # over another's
        if fl.get("name"):
            hdr["series_name"] = fl["name"]      # the legend's word for this series (draw.js reads it before its own)
        return [msg(np.array(arr), **hdr)]

    def _estimates(self, vp: dict, cap: dict, n: int) -> dict:
        values, refs, tols, why, known = {}, {}, {}, {}, set()
        for r in vp.get("rows", []):
            name = r["name"]
            v, missing = self._row_value(cap, r, n)
            ref, ref_why = self.reference(cap, r, n)
            if v is not None:
                values[name] = v
            if ref is not None:
                refs[name] = ref
            t = r.get("tolerance")
            tw = None
            if isinstance(t, (str, dict)):
                num, tw = self.tolerance(cap, t, n)
                if num is not None:
                    tols[name] = num
            if v is None:
                st = self.word_said(cap, r.get("of"), r.get("label"), n)
                why[name] = f"no estimate: {st}" if st else missing
                if st:                                  # the record's own status: a known cause, not judged
                    known.add(name)
            elif ref is None:
                why[name] = ref_why
            elif isinstance(t, (str, dict)) and name not in tols:
                why[name] = tw or f"no tolerance in the provenance for packet {n}"
        hdr = D.estimates_header(vp, values, refs, tols, why)
        for row, r in zip(hdr["rows"], vp.get("rows", [])):
            rk = self._row_record(cap, r, n)
            self._labelled(row, r, cap, n)
            if isinstance(rk, dict) and rk.get("reference_kind") in protocol.REFERENCE_KINDS:
                row["reference_kind"] = rk["reference_kind"]     # an estimate's verdict is agreement, never pass/fail
                if rk["reference_kind"] == "estimate":
                    row["referee"] = rk["referee"] if isinstance(rk.get("referee"), str) else "the reference"
                    row["verdict"] = protocol.ESTIMATE_VERDICTS.get(row["verdict"], row["verdict"])
            if rk is None:                        # a null packet record: no packet, on every row (a known cause)
                row["why"] = NO_PACKET
                if row["verdict"] == "could_not_run":
                    row["verdict"] = "not_judged"
                continue
            if row["name"] in known and row["verdict"] == "could_not_run":
                row["verdict"] = "not_judged"
            if row["verdict"] == "not_judged" and str(row.get("why", "")).startswith(COULD):
                row["verdict"] = "could_not_run"  # a tolerance path that does not resolve: no known cause
            said = rk.get("why") if isinstance(rk, dict) and isinstance(rk.get("why"), dict) else {}
            pw = next((said[f] for f in self._row_fields(r) if isinstance(said.get(f), str)), None)
            if pw and row["verdict"] in ("could_not_run", "no_tolerance", "not_judged"):   # the record's own why
                row["why"] = pw                   # (draft 5): the packet refused by design, so not judged
                if row["verdict"] == "could_not_run":
                    row["verdict"] = "not_judged"
            elif (row["verdict"] == "not_judged" and "tolerance" not in row and isinstance(rk, dict)
                  and isinstance(rk.get("could_not_run"), str)):   # the record's own reason a row has no tolerance
                row["why"] = rk["could_not_run"]
        rk = self._row_record(cap, vp["rows"][0], n) if vp.get("rows") else None
        if isinstance(rk, dict) and isinstance(rk.get("reference"), str):   # what the references are, as the record says
            hdr["note"] = f"References for this packet: {rk['reference']}."
        return hdr

    def _labelled(self, row: dict, r: dict, cap: dict, n: int) -> None:
        """A row whose field declares 'values' names its value and reference in words (``labels``), which the page
        shows in place of the code (visitor review 4: "status 0 (ok)" was an internal code). A row read against the
        packet record's 'status' says it as packet_reason does: 0 reads PACKET_FOUND, the record's own non-zero
        status its 'title'; any other code its declared label."""
        fd = next((f for f in self.points.get(r.get("of"), {}).get("fields", []) if f["name"] == r.get("field")), {})
        lab = {x["value"]: x["label"] for x in fd.get("values", [])}
        ref = r.get("reference")
        per = ref.get("per") if isinstance(ref, dict) else ref if isinstance(ref, str) else None
        if lab and isinstance(per, str) and per.rsplit(".", 1)[-1] == "status":
            rec, title = self.stimulus_packet(cap, n), self.packet_reason(cap, n)
            st = rec.get("status") if isinstance(rec, dict) else None
            lab = {**lab, 0: PACKET_FOUND, **({st: title} if title and title != NO_PACKET and st else {})}
        said = {k: lab[row[k]] for k in ("value", "reference") if self._number(row.get(k)) and row[k] in lab}
        if said:
            row["labels"] = said

    def _row_value(self, cap: dict, r: dict, n: int) -> tuple:
        """(value or None, why it is missing) of one estimates row: its ``field``, or its ``expr`` (the difference
        'a - b' of two fields of the same word)."""
        of, label = r.get("of"), r.get("label")
        word = f"the design gave no {{}} for packet {n}"   # in words: never a point id ({of}) or a word label ({label})
        if r.get("expr") is None:
            v = self.field(cap, None, n, (of, label, r.get("field")))
            return v, (None if v is not None else word.format(str(r.get("field")).replace("_", " ")))
        m = _EXPR.fullmatch(str(r["expr"]))
        if not m:
            return None, f"{COULD}: the expr {r['expr']!r} is not a difference of two fields"
        a, b = (self.field(cap, None, n, (of, label, f)) for f in m.groups())
        lost = [f for f, x in zip(m.groups(), (a, b)) if not isinstance(x, (int, float))]
        if lost:
            return None, word.format(" and ".join(lost))
        return a - b, None
