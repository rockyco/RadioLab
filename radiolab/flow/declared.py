# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The declared profile: a chain that declares its own kinds, points and views (radiolab.chain/1, the declared form).

The form is docs/radiolab-chain-1-declared.json (rules R1-R10). A declaration is a chain file that also carries
``design``, ``kinds`` and ``points``; this module checks it (``declaration_faults``, every refusal named), builds its
Registry (``registry``: kinds with ports, views and a note, and no code: a block of a declared kind emits nothing),
its TITLES and VIEWS, and runs it as a ``Live`` profile (``Declared``) over the neutral core.

What a declared block draws is a capture's stream, read by point id. The capture format is board-kit's (Phase 1 task
7); this module reads no capture file and names no format. The one place a reader plugs in is ``Declared.READER``
(radiolab.flow.declared_capture.open_dir where the edition carries the kit's reader; None where it does not, and then
every note says ``NO_READER``). Opening a capture lists its plays: a declared knob whose 'allowed' names a source
offers them (or, when none does, the profile's own ``PLAY_KNOB`` on the first block); one run is one packet of the
selected play and the loop moves the packet on (``PACKET_KNOB``). With no capture opened every block's glance is the
stated absence ``NO_CAPTURE`` (its views listed in the header, the absence its note; no view message is sent, since a
basis label is earned), never a crash and never a made-up stream.

The public filter (R5, C4): on a public tier (``Live.public``) a view is shown only when every point it reads is
public; a block with no view shown is a coarse stage (``Live.coarse``: its title and edges, no view data); the header's
points are the public ones; a view message goes out only for a view shown (``Live.sendable``). A private tier shows
every point.
"""
from __future__ import annotations

import copy
import re
from pathlib import Path

from ..core import Block, Port
from ..core.block import DTYPES
from ..views import compute, protocol
from . import chain as CH
from .live import Live
from .registry import Kind, Registry

NO_CAPTURE = "no capture opened"
NO_READER = "no capture reader in this edition"
PLAY_KNOB = "capture"     # the profile's play knob when the declaration declares none sourced from the capture file
PACKET_KNOB = "packet"    # the loop's knob: one run is one packet of the play
POINT_ID = re.compile(r"^(p[0-9]+|out)$")          # R4: a neutral id, never a channel's working name
PORT_NAME = {"inputs": re.compile(r"^i[0-9]+$"), "outputs": re.compile(r"^o[0-9]+$")}
FORMS = ("samples", "events")
SERIES_OF = ("lstf_metric", "lltf_xcorr", "trace")
Y_UNIT = {"trace": "|x|"}    # a series drawn as a magnitude: its y axis says so, as an envelope's does
# R9, the closed lists: the params each view may carry (the spec's "view params (closed lists)")
VIEW_PARAMS = {
    "correlation": {"series", "of", "lag", "window", "norm", "threshold", "plateau", "marker", "flag", "source",
                    "title", "marks"},   # draft 5: the panel's title; static marks [{at, label}] in the window's frame
    "estimates": {"rows"},
    "envelope": {"of", "marker"},           # draft 7: an envelope marker, correlation's form
    "spectrum": {"of"}, "constellation": {"of"},
    "tiles": {"of", "rate"},
}
MARKER_KEYS = {"of", "label", "field", "frame", "at", "name"}   # frame: the point whose stream the value indexes;
# name (draft 7): the marker's word on the plot and in the caption, in place of its field's
MARKER_NEEDS = {"of", "field", "frame"}
FLAG_KEYS = {"of", "field", "label", "where", "note", "lag", "source"}   # a 0/1 decision bit beside the metric;
# lag (draft 5): the bit at flag sample k belongs to the series index k - lag
RATE_KEYS = {"expected", "source"}    # the run's expected flag rate (a fraction), with its source
ROW_KEYS = {"name", "of", "label", "field", "expr", "unit", "reference", "tolerance", "source"}
REFERENCE_KEYS = {"per", "less"}       # a row's reference: a provenance path, less one of its point's fields
FIELD_KEYS = {"name", "f", "unit", "scale", "values"}   # values (draft 5): [{value, label}] of a field
POINT_KEYS = {"id", "edge", "port", "form", "public", "fields", "labels", "where"}   # where (draft 6): words kept
NO_ALIGNED = "no aligned output in this packet"
MARKED = ("correlation", "envelope")    # the views a marker may sit on (draft 7: the envelope's too)
# The keys of the session header's 'declared' (the allow-list): what a visitor's page may see of the declaration.
# The page reads none of the declaration's engineering keys ('source', a tolerance, a row's reference, a flag's
# record): a view keeps only its scalar params, a point its id and form.
SHOWN_POINT = ("id", "form")
SHOWN_PARAMS = ("of", "series", "title", "window", "threshold", "plateau", "norm", "lag")
# A text that names a file (the second line of defence): a '/'-joined name ending in a source or record suffix, or
# naming a tree of the repository. One pattern, applied by ``unpathed`` where a record's text enters a message.
FILE_TEXT = re.compile(r"[\w.\-]+(?:/[\w.\-]+)+\.(?:py|json|bin|sv|v|cpp|h)(?!\w)|(?:fixtures|results|rtl_agent|deliverables)/")
NAMES_A_FILE = "(this record's text names a file and is not shown)"
PORT_KEYS = {"name", "dtype", "rate_hz", "label"}


def unpathed(obj):
    """``obj`` with every string that names a file (``FILE_TEXT``) replaced by the stated absence, at any depth."""
    if isinstance(obj, str):
        return NAMES_A_FILE if FILE_TEXT.search(obj) else obj
    if isinstance(obj, dict):
        return {k: unpathed(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return type(obj)(unpathed(v) for v in obj)
    return obj


def _shown(params: dict) -> dict:
    """A view's params as the session header carries them: the allow-listed scalars (a point id or a list of them)."""
    def scalar(v):
        return isinstance(v, (str, int, float, bool)) or (isinstance(v, list) and all(scalar(x) for x in v))
    return {k: params[k] for k in SHOWN_PARAMS if k in params and scalar(params[k])}


def _nothing(frames, **params):
    """A declared kind runs nothing (R3): its frames are the capture's streams, read by point id."""
    return []


def _ports(kind: dict, side: str) -> tuple[Port, ...]:
    return tuple(Port(p["name"], p["dtype"], p.get("rate_hz"), p.get("label", "")) for p in kind.get(side, []))


def _knob(k: dict) -> dict:
    """A declared knob as the registry's: an 'allowed' that names its source (a capture file's list) is empty until
    a capture is opened, so no value is in range while none is."""
    if isinstance(k.get("allowed"), str):
        return {"name": k["name"], "type": "enum", "allowed": [], "source": k["allowed"]}
    return dict(k)


def registry(decl: dict) -> Registry:
    """The Registry of a declaration's ``kinds`` (checked by ``declaration_faults`` first)."""
    kinds = []
    for k in decl["kinds"]:
        ins, outs = _ports(k, "inputs"), _ports(k, "outputs")
        knobs = tuple(_knob(n) for n in k.get("knobs", []))

        def make(name, params, ins=ins, outs=outs):
            return Block(name, list(ins), list(outs), {"math": _nothing}, params)
        kinds.append(Kind(k["name"], k.get("title") or k["name"], ins, outs, make,
                          params={n["name"]: None for n in knobs}, knobs=knobs, views=tuple(k.get("views", [])),
                          note=k.get("note", "")))
    return Registry(kinds)


def titles(decl: dict) -> dict:
    """{block: title}: its kind's title."""
    by_kind = {k["name"]: k.get("title") or k["name"] for k in decl["kinds"]}
    return {b["name"]: by_kind.get(b["kind"], b["name"]) for b in decl["blocks"]}


def views(decl: dict) -> dict:
    """{block: [view, ...]}: its kind's views, in the kind's order (the first is its glance)."""
    by_kind = {k["name"]: list(k.get("views", [])) for k in decl["kinds"]}
    return {b["name"]: by_kind.get(b["kind"], []) for b in decl["blocks"]}


def view_points(params: dict) -> set[str]:
    """The point ids a view's params read: its 'of' (one id or a list), its marker's (and its frame), its flag's
    and its rows'."""
    out: set[str] = set()

    def add(v):
        if isinstance(v, str):
            out.add(v)
        elif isinstance(v, list):
            out.update(x for x in v if isinstance(x, str))
    add(params.get("of"))
    for k in ("marker", "flag"):
        if isinstance(params.get(k), dict):
            add(params[k].get("of"))
    if isinstance(params.get("marker"), dict):
        add(params["marker"].get("frame"))           # the point whose stream the marker's value indexes
    for r in params.get("rows") or []:
        if isinstance(r, dict):
            add(r.get("of"))
    return out


# -- view headers from the declared params (C3): a capture reader supplies only arrays and the decoded values --------
def _mark_name(m: dict) -> str:
    """A marker's legend word: its declared 'name' (draft 7), else the field it reads, unless that is the event's
    position ('at'); then its label."""
    if m.get("name"):
        return m["name"]
    f = m.get("field")
    return f if f not in (None, "at") else (m.get("label") or "marker")


def point_words(decl: dict, pid, block: str | None = None) -> str:
    """A point in a visitor's words, never its id (the second review of 2026-12-18): the tapped port's 'label' (else
    its name) and the block it leaves or enters. Seen from ``block`` (the panel's), a tap on that block's output is
    'out of' it and on its input 'into' it; else an edge reads 'into' its destination, a port as its side says."""
    p = next((x for x in decl.get("points", []) if isinstance(x, dict) and x.get("id") == pid), None)
    if p is None:
        return "a stream the declaration does not name"
    names = titles(decl)

    def port(ref: str):
        blk, _, name = ref.strip().partition(".")
        kind = next((b["kind"] for b in decl["blocks"] if b["name"] == blk), None)
        k = next((k for k in decl["kinds"] if k["name"] == kind), {})
        side, q = next(((s, q) for s in ("outputs", "inputs") for q in k.get(s, []) if q.get("name") == name),
                       ("outputs", {}))
        return blk, side, q.get("label") or name or "stream"
    if p.get("edge"):
        src, _, dst = p["edge"].partition("->")
        sb, _, lab = port(src)
        db = dst.strip().partition(".")[0]
        where = f"out of {names.get(sb, sb)}" if block == sb else f"into {names.get(db, db)}"
    else:
        sb, side, lab = port(p.get("port") or "")
        where = f"{'into' if side == 'inputs' else 'out of'} {names.get(sb, sb)}"
    return f"the {lab} {where}"


def correlation_header(params: dict, *, at=None, ref_at=None, series: str | None = None, drawn: int | None = None,
                       decl: dict | None = None) -> dict:
    """The header fields of a correlation message from its view's declared params: ``series`` (``params['series']``
    unless given, e.g. 'flag' for the decision bit, or '<series>_ref' for the reference stream), ``threshold``,
    ``plateau`` and, over a ``window`` [a, b], the window and ``markers`` [{at, label}] (the design's ``at`` and the
    referee's ``ref_at``); without a window, the one ``marker`` {at, label} at the design's decision ``at``. A
    marker whose index is None (not decoded) is left out. ``drawn`` (the length of the drawn data) bounds the drawn
    axis [a, a + drawn): a marker outside it is not drawn (``markers`` lists only those inside, possibly none) and
    the ``note`` gives its value in the frame of its own point instead, since a marker's index is its point's and
    may not be the view's. A marker drawn at 'at' is labelled '<name> = <value>' and says, in ``said``, where it sits
    here and what its value counts; a point is named in words (``point_words`` of ``decl``), never by its id."""
    def words(pid):
        return point_words(decl, pid) if decl is not None else "its point's stream"
    h = {"series": series or params.get("series", "metric")}
    for k in ("threshold", "plateau", "norm", "title"):
        if params.get(k) is not None:
            h[k] = params[k]
    if params.get("series") in Y_UNIT:
        h["y_unit"] = Y_UNIT[params["series"]]
    m = params.get("marker") if isinstance(params.get("marker"), dict) else None
    name = _mark_name(m) if m else None
    w = params.get("window")
    windowed = isinstance(w, list) and len(w) == 2
    if windowed:
        h["window"] = list(w)
    lo = int(w[0]) if windowed else 0
    fixed = [dict(k) for k in params.get("marks") or [] if drawn is None or lo <= k["at"] < lo + drawn]
    if not m:
        if fixed:
            h["markers"] = fixed
        return h
    frame = m.get("frame", m.get("of"))
    vals = [(a, lab) for a, lab in ((at, name), (ref_at, f"{name} (reference)")) if a is not None]
    if not vals and drawn is not None:     # a marker the packet does not carry: said in words, never dropped silently
        h["note"] = f"{name}: none in this packet"
    if not windowed:
        vals = vals[:1]
    if "at" in m:                          # drawn at 'at' in the frame; the field's value is the label's
        marks = [{"at": m["at"], "label": lab if m.get("name") else f"{lab} = {v}",   # a declared name: its word alone
                  "said": f"{lab}: sample {m['at']} here ({v} in {words(m.get('of'))})"} for v, lab in vals]
    else:
        marks = [{"at": v, "label": lab} for v, lab in vals]
    out = []
    if m.get("frame") is not None and m["frame"] != params.get("of"):
        out = [f"{lab}: sample {v} of {words(frame)}; not in this view, which draws {words(params.get('of'))}"
               for v, lab in vals]
        marks = []
    elif drawn is not None:
        lo = int(w[0]) if windowed else 0
        out = [f"{k['label']}: sample {k['at']} of {words(frame)}; not in this window" for k in marks
               if not lo <= k["at"] < lo + drawn]
        marks = [k for k in marks if lo <= k["at"] < lo + drawn]
    if out:
        h["note"] = "; ".join(out)
    if not vals and "note" in h:           # the absence's words above stand alone
        return {**h, "markers": fixed or []}   # an empty list, so the page drops the last packet's marker
    if fixed:                              # the declared static marks draw beside the design's markers
        marks = marks + fixed
    if windowed or fixed or (not marks and (out or drawn is not None)):
        h["markers"] = marks
    elif marks:
        h["marker"] = marks[0]
    return h


def marker_read(decl: dict | None, params: dict) -> dict:
    """A view's params with its marker read against its point (review 3, N6): a marker 'label' its point does not
    declare among its labels filters no event (it would match none, and the marker would never draw); it is the
    marker's word on the plot (its 'name', unless one is declared), and the first event carrying the field gives
    the value. A declared label, or a point declaring no labels, leaves the marker as declared."""
    m = params.get("marker")
    if not isinstance(m, dict) or m.get("label") is None or decl is None:
        return params
    pt = next((p for p in decl.get("points") or [] if isinstance(p, dict) and p.get("id") == m.get("of")), {})
    said = {x.get("label") for x in pt.get("labels") or [] if isinstance(x, dict)}
    if not said or m["label"] in said:
        return params
    return {**params, "marker": {**m, "name": m.get("name") or m["label"], "label": None}}


def flag_read(decl: dict | None, flag: dict) -> dict:
    """A view's 'flag' read against its point, by the marker rule (review 3, N6): a 'label' among the point's
    declared labels filters its events; any other label (a point declaring none included) filters nothing, since it
    would match no event and the series would be all gaps: it is the series' word, its legend ('name')."""
    lab = flag.get("label")
    if lab is None:
        return flag
    pt = next((p for p in (decl or {}).get("points") or [] if isinstance(p, dict) and p.get("id") == flag.get("of")), {})
    if lab in {x.get("label") for x in pt.get("labels") or [] if isinstance(x, dict)}:
        return flag
    return {**flag, "name": flag.get("name") or lab, "label": None}


def envelope_marks(params: dict, *, at=None, drawn: int | None = None, decl: dict | None = None) -> dict:
    """An envelope view's marker (draft 7), in correlation's form: ``markers`` [{at, label}] drawn only on the view
    whose 'of' is the marker's frame and inside the ``drawn`` samples; otherwise none, and the value in words in
    ``note``. {} without a marker."""
    if not isinstance(params.get("marker"), dict):
        return {}
    h = correlation_header({"of": params.get("of"), "marker": params["marker"]}, at=at, drawn=drawn, decl=decl)
    return {"markers": [h["marker"]] if "marker" in h else h.get("markers", []),
            **({"note": h["note"]} if h.get("note") else {})}


def _per(t) -> str:
    return t["per"] if isinstance(t, dict) else str(t)


def estimates_header(params: dict, values: dict, references: dict, tolerances: dict | None = None,
                     why: dict | None = None) -> dict:
    """The ``rows`` of an estimates message, one per declared row, by name: {name, unit, value, reference,
    tolerance, verdict[, why]}. A declared numeric tolerance is used as is (0: exact); a declared null is none (the
    verdict 'no_tolerance', never a pass); a declared string names a per-capture source, so the number comes from
    ``tolerances`` and, absent there, the row has no tolerance key and reads not_judged (a value is there, nothing
    judges it). A missing value or reference reads could_not_run; ``why`` says why, per row."""
    tolerances, why = tolerances or {}, why or {}
    rows = []
    for r in params.get("rows", []):
        n, t = r["name"], r.get("tolerance")
        row = {"name": n, "unit": r.get("unit", ""), "value": values.get(n), "reference": references.get(n)}
        if isinstance(t, (str, dict)):              # a per-capture source: the number arrives with the capture
            t = tolerances.get(n, ...)
        if t is not ...:
            row["tolerance"] = t
        v, ref = row["value"], row["reference"]
        if v is None or ref is None:                # a value or reference that does not exist
            row["verdict"] = "could_not_run"
            row["why"] = why.get(n) or f"no {'value' if v is None else 'reference'} for this capture"
        elif t is ...:                              # both there, nothing to judge them by: not judged, never a failure
            row["verdict"] = "not_judged"
            row["why"] = why.get(n) or f"no tolerance ({_per(r['tolerance'])}) for this capture"
        elif t is None:
            row["verdict"] = "no_tolerance"
        else:
            row["verdict"] = "pass" if abs(v - ref) <= t else "fail"
        if v is not None and ref is not None:
            row["difference"] = v - ref
        if n in why and "why" not in row:
            row["why"] = why[n]
        rows.append(row)
    return {"rows": rows}


def tiles_rate(params: dict, flagged: int, of: int) -> dict:
    """The ``rate`` of a tiles message: packets flagged of the run's, beside the declared expected fraction; {}
    when the view declares no rate."""
    r = params.get("rate")
    return {"rate": {"flagged": int(flagged), "of": int(of), "expected": r["expected"]}} if isinstance(r, dict) else {}


def _kind_faults(kinds) -> list[str]:
    if not isinstance(kinds, list) or not kinds:
        return ["'kinds' is a non-empty list"]
    out, seen = [], set()
    for i, k in enumerate(kinds):
        if not isinstance(k, dict) or not isinstance(k.get("name"), str) or not k["name"]:
            out.append(f"kind {i}: needs a 'name' (a non-empty string)")
            continue
        name = k["name"]
        if name in seen:
            out.append(f"kind {name!r} is declared twice")
        seen.add(name)
        for key in ("code", "make", "factory", "backends"):
            if key in k:
                out.append(f"kind {name!r}: a declared kind runs nothing (R3); it carries {key!r}")
        for side in ("inputs", "outputs"):
            ports = k.get(side, [])
            if not isinstance(ports, list):
                out.append(f"kind {name!r}: {side} is a list")
                continue
            for p in ports:
                if not isinstance(p, dict) or not isinstance(p.get("name"), str):
                    out.append(f"kind {name!r}: an {side[:-1]} needs a 'name'")
                    continue
                if not PORT_NAME[side].match(p["name"]):
                    out.append(f"kind {name!r}: port {p['name']!r} is not neutral (an {side[:-1]} is "
                               f"{PORT_NAME[side].pattern}; its page tag is its 'label', R4)")
                if extra := sorted(set(p) - PORT_KEYS):
                    out.append(f"kind {name!r}: port {p['name']!r} carries {extra} (a port is {sorted(PORT_KEYS)})")
                if p.get("dtype") not in DTYPES:
                    out.append(f"kind {name!r}: port {p['name']!r} dtype {p.get('dtype')!r} not in {sorted(DTYPES)}")
        vs = k.get("views", [])
        if not isinstance(vs, list) or not vs:
            out.append(f"kind {name!r}: 'views' is a non-empty list (its first view is its glance)")
            continue
        for v in vs:
            if v not in protocol.VIEWS:
                out.append(f"kind {name!r}: view {v!r} is not a view of the protocol ({list(protocol.VIEWS)})")
        for n in k.get("knobs", []):
            if not isinstance(n, dict) or not isinstance(n.get("name"), str):
                out.append(f"kind {name!r}: a knob needs a 'name'")
    return out


def _endpoints(decl: dict) -> tuple[set[str], set[str]]:
    """(the edges as a declaration spells them, 'src -> dst'; every port, 'block.port')."""
    edges = {f"{e.get('src')} -> {e.get('dst')}" for e in decl["edges"] if isinstance(e, dict)}
    kinds = {k["name"]: k for k in decl["kinds"]}
    ports = set()
    for b in decl["blocks"]:
        k = kinds.get(b.get("kind")) if isinstance(b, dict) else None
        for side in ("inputs", "outputs"):
            ports.update(f"{b['name']}.{p['name']}" for p in (k or {}).get(side, []) if isinstance(p, dict))
    return edges, ports


def _point_faults(decl: dict) -> list[str]:
    points = decl.get("points")
    if not isinstance(points, list):
        return ["'points' is a list"]
    edges, ports = _endpoints(decl)
    out, seen = [], set()
    for i, p in enumerate(points):
        if not isinstance(p, dict) or not isinstance(p.get("id"), str):
            out.append(f"point {i}: needs an 'id' (a string)")
            continue
        pid = p["id"]
        if not POINT_ID.match(pid):
            out.append(f"point {pid!r}: the id is not neutral ({POINT_ID.pattern}, R4): a channel's working name "
                       "never appears in a lab file")
        if pid in seen:
            out.append(f"point {pid!r} is declared twice")
        seen.add(pid)
        if ("edge" in p) == ("port" in p):
            out.append(f"point {pid!r}: taps one edge ('edge') or one port ('port'), not {'both' if 'edge' in p else 'neither'}")
        elif "edge" in p and p["edge"] not in edges:
            out.append(f"point {pid!r}: edge {p['edge']!r} is not an edge of the chain (spelled 'src -> dst' as in "
                       "'edges')")
        elif "port" in p and p["port"] not in ports:
            out.append(f"point {pid!r}: port {p['port']!r} is not a port of the chain's blocks")
        if p.get("form") not in FORMS:
            out.append(f"point {pid!r}: form {p.get('form')!r} not in {list(FORMS)}")
        if "public" in p and not isinstance(p["public"], bool):
            out.append(f"point {pid!r}: public is true or false")
        fields = p.get("fields")
        if not isinstance(fields, list) or not fields:
            out.append(f"point {pid!r}: 'fields' is a non-empty list of {sorted(FIELD_KEYS)}")
            continue
        names = []
        for f in fields:
            if not isinstance(f, dict) or not isinstance(f.get("name"), str):
                out.append(f"point {pid!r}: a field needs a 'name'")
                continue
            names.append(f["name"])
            if "values" in f and not _values_ok(f["values"]):
                out.append(f"point {pid!r}: field {f['name']!r} values is [{{value (an integer), label (a string)}}] (R6)")
            if extra := sorted(set(f) - FIELD_KEYS):
                out.append(f"point {pid!r}: field {f['name']!r} carries {extra}; its bits are the capture's (R6), "
                           f"a field here is {sorted(FIELD_KEYS)}")
        if len(set(names)) != len(names):
            out.append(f"point {pid!r}: duplicate field names {names}")
        if extra := sorted(set(p) - POINT_KEYS):
            out.append(f"point {pid!r}: carries {extra}; a point is {sorted(POINT_KEYS)} (R6)")
        if "where" in p and not (p.get("form") == "samples" and _where_ok(p["where"])
                                 and p["where"]["field"] in names):
            out.append(f"point {pid!r}: 'where' is {{field (one of its fields {names}), in: [integers]}} on a "
                       "samples point (R6, draft 6)")
        if p.get("form") == "events":
            if "kind" not in names:
                out.append(f"point {pid!r}: an event point has a selector field 'kind' (R6)")
            if not isinstance(p.get("labels"), list):
                out.append(f"point {pid!r}: an event point has 'labels' [{{value, label}}] (R6)")
    return out


def _fraction(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and 0 <= x <= 1


TOLERANCE_KEYS = {"per", "source", "k", "leg", "expected_flag_rate"}


def _index(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and v >= 0


def _values_ok(v) -> bool:
    """A field's 'values' (draft 5): [{value, label}], each value an integer said once, each label a string."""
    ok = isinstance(v, list) and all(isinstance(x, dict) and set(x) == {"value", "label"}
                                     and isinstance(x["value"], int) and not isinstance(x["value"], bool)
                                     and isinstance(x["label"], str) and bool(x["label"]) for x in v)
    return ok and len({x["value"] for x in v}) == len(v)


def _marks_ok(m) -> bool:
    """A correlation's 'marks' (draft 5): [{at (a sample index), label}]."""
    return isinstance(m, list) and all(isinstance(x, dict) and set(x) == {"at", "label"} and _index(x["at"])
                                       and isinstance(x["label"], str) for x in m)


def _where_ok(w) -> bool:
    """A 'where': {field, in: [integers]}: a flag (or a samples point, draft 6) keeps only the words whose field is
    in the list."""
    return (isinstance(w, dict) and set(w) == {"field", "in"} and isinstance(w["field"], str) and bool(w["field"])
            and isinstance(w["in"], list) and all(isinstance(x, int) and not isinstance(x, bool) for x in w["in"]))


def _reference_ok(r, fields) -> bool:
    """A row's 'reference': {per[, less]}, 'per' a dotted provenance path ('packets[n]' this packet), 'less' a field
    of the row's own point subtracted from it."""
    return (isinstance(r, dict) and set(r) <= REFERENCE_KEYS and isinstance(r.get("per"), str) and bool(r["per"])
            and ("less" not in r or r["less"] in fields))


def _tolerance_ok(t) -> bool:
    """A row's declared tolerance: a number >= 0 (0: exact), null (none declared), a string naming the source of
    a per-capture tolerance, or that source as an object {per, source[, k, leg, expected_flag_rate]} ('per' where
    the capture holds the number, 'leg' its key there). A per-capture number arrives per message, never computed by
    the page."""
    if isinstance(t, dict):
        return (set(t) <= TOLERANCE_KEYS and isinstance(t.get("per"), str) and bool(t["per"])
                and isinstance(t.get("source"), str) and bool(t["source"])
                and ("leg" not in t or isinstance(t["leg"], str))
                and ("expected_flag_rate" not in t or _fraction(t["expected_flag_rate"]))
                and ("k" not in t or (isinstance(t["k"], (int, float)) and not isinstance(t["k"], bool) and t["k"] > 0)))
    return t is None or isinstance(t, str) or (isinstance(t, (int, float)) and not isinstance(t, bool) and t >= 0)


def _view_faults(decl: dict) -> list[str]:
    vmap = decl.get("views", {})
    if not isinstance(vmap, dict):
        return ["'views' is an object {block: {view: params}}"]
    have = views(decl)
    pids = {p.get("id") for p in decl.get("points") or [] if isinstance(p, dict)}
    fields_of = {p.get("id"): {f.get("name") for f in p.get("fields", []) if isinstance(f, dict)}
                 for p in decl.get("points", []) if isinstance(p, dict)}
    out = []
    for block, vs in vmap.items():
        if block not in have:
            out.append(f"views of {block!r}: no such block")
            continue
        if not isinstance(vs, dict):
            out.append(f"views of {block!r}: an object {{view: params}}")
            continue
        for view, params in vs.items():
            where = f"{block}.{view}"
            if view not in protocol.VIEWS:
                out.append(f"{where}: {view!r} is not a view of the protocol ({list(protocol.VIEWS)})")
                continue
            if view not in have[block]:
                out.append(f"{where}: not a view of its kind ({have[block]})")
            if view not in VIEW_PARAMS:
                out.append(f"{where}: the view has no declared params list (R9: {sorted(VIEW_PARAMS)})")
                continue
            if not isinstance(params, dict):
                out.append(f"{where}: params is an object")
                continue
            if extra := sorted(set(params) - VIEW_PARAMS[view]):
                out.append(f"{where}: param {extra} is not in the closed list {sorted(VIEW_PARAMS[view])} (R9)")
            if view == "correlation":
                if "series" in params and params["series"] not in SERIES_OF:
                    out.append(f"{where}: series {params['series']!r} not in {list(SERIES_OF)}")
                if "norm" in params and params["norm"] not in compute.LSTF_NORMS:
                    out.append(f"{where}: norm {params['norm']!r} not in {list(compute.LSTF_NORMS)}")
            if view in MARKED:
                m = params.get("marker")
                if m is not None and (not isinstance(m, dict) or set(m) - MARKER_KEYS or not MARKER_NEEDS <= set(m)
                                      or ("at" in m and not _index(m["at"]))
                                      or ("name" in m and not (isinstance(m["name"], str) and m["name"]))):
                    out.append(f"{where}: marker is {{of, label, field, frame[, at (a sample index)][, name (a "
                               f"string)]}} (R9)")
                elif m is not None and m["frame"] not in pids:
                    out.append(f"{where}: marker frame {m['frame']!r} is not a declared point")
            if view == "correlation":
                f = params.get("flag")
                if f is not None and (not isinstance(f, dict) or set(f) - FLAG_KEYS or not {"of", "field"} <= set(f)
                                      or ("where" in f and not _where_ok(f["where"]))
                                      or ("lag" in f and not _index(f["lag"]))):
                    out.append(f"{where}: flag is {{of, field[, label][, where {{field, in: [integers]}}][, lag (an "
                               "integer >= 0), source]}} (R9)")
                if "title" in params and not (isinstance(params["title"], str) and params["title"]):
                    out.append(f"{where}: title is a string (R9)")
                if "marks" in params and not _marks_ok(params["marks"]):
                    out.append(f"{where}: marks is [{{at (a sample index), label}}] (R9)")
            r = params.get("rate") if view == "tiles" else None
            if r is not None and (not isinstance(r, dict) or set(r) - RATE_KEYS or not _fraction(r.get("expected"))):
                out.append(f"{where}: rate is {{expected (a fraction 0..1), source}} (R9)")
            for r in params.get("rows", []) if view == "estimates" else []:
                if not isinstance(r, dict) or (extra := sorted(set(r) - ROW_KEYS)):
                    out.append(f"{where}: a row carries {extra if isinstance(r, dict) else r!r}; a row is "
                               f"{sorted(ROW_KEYS)} (R9)")
                elif ("field" in r) == ("expr" in r):
                    out.append(f"{where}: row {r.get('name')!r} has one of 'field' and 'expr'")
                elif "reference" in r and not _reference_ok(r["reference"], fields_of.get(r.get("of"), ())):
                    out.append(f"{where}: row {r.get('name')!r} reference is {{per (a provenance path)[, less (a "
                               f"field of point {r.get('of')})]}} (R9)")
                elif not _tolerance_ok(r.get("tolerance")):
                    out.append(f"{where}: row {r.get('name')!r} tolerance is a number >= 0, null (none), a string "
                               "naming its per-capture source or {per, source[, k, leg, expected_flag_rate]}")
            for pid in sorted(view_points(params) - pids):
                out.append(f"{where}: reads point {pid!r}, which the declaration does not declare")
    return out


def declaration_faults(decl) -> list[str]:
    """Every fault of a declared chain: its own parts first (design digest, kinds, points, views), then, once its
    kinds are good, every check radiolab.flow.chain.faults makes against the Registry they build (R1). Empty: good."""
    if not isinstance(decl, dict):
        return [f"a declared chain is a JSON object, not {type(decl).__name__}"]
    if "kinds" not in decl:
        return ["not a declared chain: it carries no 'kinds' (R2); a hand-written profile's chain opens with that "
                "profile"]
    design = decl.get("design")
    out = []
    if not isinstance(design, dict) or not isinstance(design.get("digest"), str) or not design["digest"]:
        out.append("design: no digest ('design.digest', the emitter's digest of the network and its constants, R8)")
    kf = _kind_faults(decl["kinds"])
    out += kf
    if kf or not isinstance(decl.get("blocks"), list) or not isinstance(decl.get("edges"), list):
        return out + ([] if kf else CH.faults(decl, Registry()))
    found = CH.faults(decl, registry(decl))
    if found:                                    # an unknown kind, a bad edge: the points and views would mislead
        return out + found
    return out + _point_faults(decl) + _view_faults(decl)


class _NoCapture:
    """The session of a declared chain: no code runs (R3); with a capture opened it names the packet drawn
    (``at`` = (play, packet)), else nothing."""

    def __init__(self, graph, backend_block: str, backend: str = "math", at=None) -> None:
        self.graph, self.base, self.at = graph, None, at
        self.run = {"packets": 0 if at is None else 1, "wall_s": 0.0, "packets_per_s": None}
        self.backends = {backend_block: backend}

    def set_backend(self, block: str, backend: str) -> None:
        self.backends[block] = backend

    def process(self) -> None:
        """Nothing runs: a declared kind has no code (R3)."""


class Declared(Live):
    """A Live profile over a declaration (the module docstring). Not in radiolab.demos.catalogue: a profile there
    names a real declaration of its own."""

    SERIES = "0.3"
    DEMO = "declared"
    RELEASE_NOTES = None                            # the core's release notes are the Wi-Fi demo's: none apply here
    DECLARED = True
    LOOP_PARAM = None
    FIXED_FRONT = ()
    CHAIN_EDIT = False                              # a declaration is the design's: the page offers no editor on it
    LOOP_PINS = True                                # a packet set is that packet, held (the stream pauses on it)
    # The capture reader plugs in here (board-kit, Phase 1 task 7: its format, its reader): a callable
    # (path, declaration) -> capture; set below from radiolab.flow.declared_capture where the edition carries the
    # kit's reader. None: no capture opens and every glance says NO_CAPTURE (and NO_READER).
    READER = None

    def __init__(self, cache_dir: Path, declaration: dict, board=None) -> None:
        found = declaration_faults(declaration)
        if found:
            raise CH.ChainError(found)
        first = declaration["blocks"][0]["name"]
        self.BACKEND_BLOCK = self.CAPTURE_BLOCK = first
        self.DEFAULTS = {"views": {}, **{b["name"]: {} for b in declaration["blocks"]}}
        self.DEFAULTS[first]["backend"] = "math"
        self.play_knob = _sourced(declaration) or (first, PLAY_KNOB)
        self.DEFAULTS[self.play_knob[0]][self.play_knob[1]] = None
        self.DEFAULTS[first][PACKET_KNOB] = 0
        self.LOOP_PARAM = (first, PACKET_KNOB)
        self.capture = None
        super().__init__(cache_dir, None, board)
        self.use_chain(declaration)
        self._build()

    # -- the declaration ------------------------------------------------------------------------------
    def required(self) -> dict:
        return {}                                   # the declaration is the chain: its blocks are what it declares

    def chain_faults(self, chain) -> list[str]:
        return declaration_faults(chain)

    def _declare(self) -> None:
        self.REGISTRY = registry(self.chain)
        self.TITLES, self.VIEWS = titles(self.chain), views(self.chain)
        self.points = {p["id"]: p for p in self.chain["points"]}
        self.params = copy.deepcopy(self.chain.get("views", {}))

    def _compute(self, values: dict, session=None, name: str = "session"):
        self._declare()
        graph = self.chain_graph()
        backend = values[self.BACKEND_BLOCK].get("backend", "math")
        play = values[self.play_knob[0]].get(self.play_knob[1])
        at = None if self.capture is None or play is None else (play, values[self.BACKEND_BLOCK][PACKET_KNOB])
        return graph, _NoCapture(graph, self.BACKEND_BLOCK, backend, at)

    def open_capture(self, path, play: str | None = None) -> None:
        """Open a capture through ``READER`` (refused, by name, where none is plugged in) and draw packet 0 of
        ``play`` (default: its first play)."""
        if self.READER is None:
            raise NotImplementedError(f"{NO_CAPTURE}: {NO_READER} (board-kit's format plugs in at Declared.READER)")
        capture = self.READER(Path(path), self.chain)
        names = capture.names(self._kit_basis())
        if play is not None and play not in names:
            raise ValueError(f"no play {play!r} in {path} (plays: {names})")
        self.capture = capture
        blk, knob = self.play_knob
        self.values[blk][knob] = play or (names[0] if names else None)
        self.values[self.BACKEND_BLOCK][PACKET_KNOB] = self._packets()[0] if self._packets() else 0
        self._build()

    def _kit_basis(self, backend: str | None = None) -> str:
        from .declared_capture import BACKEND_BASIS
        return BACKEND_BASIS.get(backend or self.values[self.BACKEND_BLOCK].get("backend", "math"), "model")

    def _packets(self) -> list[int]:
        if self.capture is None:
            return []
        play = self.values[self.play_knob[0]].get(self.play_knob[1])
        return self.capture.packets(play, self._kit_basis()) if play is not None else []

    def extra_backends(self) -> list[str]:
        from .declared_capture import BACKEND_BASIS
        have = set(self.capture.bases()) if self.capture is not None else set()
        return [b for b, kit in BACKEND_BASIS.items() if b not in ("math", "board") and kit in have]

    def digest_fault(self, digest: str) -> str | None:
        """R8: why a capture of design ``digest`` may not draw on this chain (None: it may)."""
        ours = self.chain["design"]["digest"]
        return None if digest == ours else f"the capture is of design {digest}, this chain of {ours}: refused (R8)"

    # -- the tier (R5) ------------------------------------------------------------------------------------
    def shown_point(self, pid: str) -> bool:
        return not self.public or self.points.get(pid, {}).get("public", False) is True

    def block_views(self, name: str, backend: str) -> list[str]:
        """Its kind's views; on a public tier only those whose every point is public."""
        mine = self.params.get(name, {})
        return [v for v in self.VIEWS.get(name, []) if all(self.shown_point(p) for p in view_points(mine.get(v, {})))
                and (not self.public or view_points(mine.get(v, {})))]

    def coarse(self, backend: str) -> set:
        return {b["name"] for b in self.chain["blocks"] if self.public and not self.block_views(b["name"], backend)}

    def sendable(self, view: str, header: dict) -> bool:
        b = header.get("block")
        return b is None or view in self.block_views(b, self.streaming())

    def block_note(self, name: str, backend: str) -> str | None:
        if self.capture is not None:
            return None
        absent = NO_CAPTURE if self.READER is not None else f"{NO_CAPTURE}: {NO_READER}"
        note = self._kind_note(name)
        return f"{absent}. {note}" if note else absent

    def _kind_note(self, name: str) -> str | None:
        kind = next((b["kind"] for b in self.chain["blocks"] if b["name"] == name), None)
        k = self.REGISTRY.get(kind) if kind else None
        return (k.note or None) if k else None

    def recorded(self, backend: str) -> bool:
        """Every view is a capture's, replayed: never computed or captured now."""
        return self.capture is not None

    def header_extra(self, hdr: dict, backend: str) -> None:
        """The declaration as this tier may see it: the design's digest (its name too, on a private tier), the
        points shown and the params of the views shown; and the capture, none. The status word says a model-only
        replay as one ("model replay"), and ``bases`` lists the bases the backends offered here draw on."""
        from .declared_capture import protocol_basis
        if self.recorded(backend) and self.backends() == ["math"]:
            hdr["stream"] = "model replay"
        hdr["bases"] = sorted({protocol_basis(self._kit_basis(b)) for b in self.backends()})
        coarse = self.coarse(backend)
        design = self.chain["design"]
        hdr["declared"] = {
            "design": {"digest": design["digest"], **({} if self.public else {"name": design.get("name")})},
            "points": [{k: p[k] for k in SHOWN_POINT if k in p} for pid, p in self.points.items()
                       if self.shown_point(pid)],
            "views": {b: {v: _shown(self.params.get(b, {}).get(v, {})) for v in self.block_views(b, backend)}
                      for b in self.VIEWS if b not in coarse},
            "capture": None if self.capture is None or self.session.at is None else {
                "play": self.session.at[0], "packet": self.session.at[1], "basis": self._kit_basis(backend),
                "plays": self.capture.names(self._kit_basis(backend)), "packets": len(self._packets())}}
        if self.public:                        # a public page reads none of it: the design's digest alone
            hdr["declared"] = {"design": {"digest": design["digest"]}}
        hdr.update(unpathed(dict(hdr)))        # every text the header carries, a file's name never among them

    # -- what the browser draws ---------------------------------------------------------------------------
    def knobs(self, backend: str) -> dict:
        """The kinds' knobs, a knob sourced from the capture file offering its plays; with a capture opened, the
        play knob (the profile's own where the declaration declares none) and the packet knob the loop moves."""
        plays = self.capture.names(self._kit_basis(backend)) if self.capture is not None else []
        out = {"views": []}
        for b in self.chain["blocks"]:
            ks = []
            for k in self.REGISTRY.get(b["kind"]).knobs:
                k = {"label": k["name"], "disabled": {}, **k}
                if "source" in k:
                    k.update(self._play_words(plays, backend))
                ks.append(self._valued(b["name"], k))
            out[b["name"]] = ks
        if self.capture is not None:
            blk, name = self.play_knob
            if not any(k["name"] == name for k in out[blk]):
                out[blk].append(self._valued(blk, {"name": name, "type": "enum", "label": "capture",
                                                   "disabled": {}, "source": "the opened capture directory's plays",
                                                   **self._play_words(plays, backend)}))
            out[self.BACKEND_BLOCK].append(self._valued(self.BACKEND_BLOCK, {
                "name": PACKET_KNOB, "type": "enum", "label": "packet", "allowed": self._packets(), "disabled": {},
                **self._packet_words(backend)}))
        return unpathed(out)

    def _valued(self, block: str, k: dict) -> dict:
        """A knob with the value the run is at (the page marks it), where one is set."""
        v = self.values.get(block, {}).get(k["name"])
        return {**k, "value": v} if v is not None else k

    def _packet_words(self, backend: str) -> dict:
        """Each packet read by its index and its provenance title ('1 · TGn-D, 10 dB, -150 kHz'), where it has one."""
        play = self.values[self.play_knob[0]].get(self.play_knob[1])
        said = {n: self.capture.packet_title(play, self._kit_basis(backend), n) for n in self._packets()}
        return {"labels": {n: f"{n} · {t}" for n, t in said.items() if t}} if any(said.values()) else {}

    def _play_words(self, plays: list, backend: str) -> dict:
        """The plays offered, each read by its capture's title (its summary the tooltip) where it carries one."""
        said = {p: self.capture.label(p, self._kit_basis(backend)) for p in plays}
        return {"allowed": list(plays), **({"labels": {p: t for p, (t, _) in said.items() if t}}
                                          if any(t for t, _ in said.values()) else {}),
                **({"tips": {p: u for p, (_, u) in said.items() if u}} if any(u for _, u in said.values()) else {})}

    def settle(self, block: str) -> list[str]:
        """A new play starts at its first packet."""
        if block == self.play_knob[0] and self.capture is not None:
            pk = self._packets()
            if self.values[self.BACKEND_BLOCK][PACKET_KNOB] not in pk:
                self.values[self.BACKEND_BLOCK][PACKET_KNOB] = pk[0] if pk else 0
                return [f"packet {self.values[self.BACKEND_BLOCK][PACKET_KNOB]} of the play"]
        return []

    def _apply(self, block: str, param: str, value) -> list[str]:
        """A play or a packet: the run is that packet, drawn again from the capture (nothing runs, R3)."""
        if (block, param) in (self.play_knob, self.LOOP_PARAM):
            self.graph, self.session = self._compute(self.values)
            return [b["name"] for b in self.chain["blocks"]]
        return []

    def next_values(self) -> dict:
        """The loop's next run: the play's next packet (back to its first after the last)."""
        values = copy.deepcopy(self.values)
        pk = self._packets()
        if pk:
            cur = values[self.BACKEND_BLOCK][PACKET_KNOB]
            later = [n for n in pk if n > cur]
            values[self.BACKEND_BLOCK][PACKET_KNOB] = later[0] if later else pk[0]
        return values

    def view_state(self, state: dict, views: dict) -> dict:
        return state

    def _run_ahead(self) -> None:
        """Nothing to compute ahead: a declared chain runs nothing."""

    def emit(self, session, views, state):
        """With no capture opened: no view message at all. A basis label is earned, and nothing drew these views;
        the absence is each block's note (``block_note``), and the header still lists each block's views. With one,
        the reader's messages of the session's packet, for the views this tier shows."""
        if self.capture is None or session.at is None:
            return iter(())
        backend = session.backends[self.BACKEND_BLOCK]
        play, n = session.at
        msgs = self.capture.messages(play, self._kit_basis(backend), n, self.params,
                                     lambda b: self.block_views(b, backend))
        if self.public:                        # the tapped point's id (a private-tier data attribute) stays here
            msgs = [(v, {k: x for k, x in h.items() if k != "point"}, body) for v, h, body in msgs]
        return iter(msgs)


def _sourced(decl: dict):
    """(block, knob) of the first declared knob whose 'allowed' names a source (the capture file's plays), or None."""
    kinds = {k["name"]: k for k in decl["kinds"]}
    for b in decl["blocks"]:
        for k in kinds.get(b["kind"], {}).get("knobs", []):
            if isinstance(k.get("allowed"), str):
                return b["name"], k["name"]
    return None


def _open_dir(path, declaration: dict):
    """The kit's reader (declared_capture.open_dir), imported on first use: declared_capture imports this module."""
    from . import declared_capture
    return declared_capture.open_dir(path, declaration)


def _kit_reader() -> bool:
    """Whether this edition carries the kit's capture module (the open edition does not: harness code)."""
    try:
        from ..io import kit_capture  # noqa: F401
    except ImportError:
        return False
    return True


Declared.READER = staticmethod(_open_dir) if _kit_reader() else None


LOCAL_HOSTS = ("127.0.0.1", "localhost")


def main(argv=None) -> int:
    """``serve --chain FILE --captures DIR``: the declared profile over a capture directory, on the private tier
    (radiolab.views.server, as radiolab.demos.wifi serves), bound to this host only."""
    import argparse
    import json
    import tempfile
    ap = argparse.ArgumentParser(prog="python -m radiolab.flow.declared", description=main.__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sp = sub.add_parser("serve", help="animate a declaration's captures in the browser (private tier)")
    sp.add_argument("--chain", type=Path, required=True, help="the declaration (radiolab.chain/1, declared form)")
    sp.add_argument("--captures", type=Path, required=True, help="a directory of kit Collections (one per play)")
    sp.add_argument("--play", default=None, help="the play to open first (default: the directory's first)")
    sp.add_argument("--host", default="127.0.0.1", help=f"one of {', '.join(LOCAL_HOSTS)}: the private tier only")
    sp.add_argument("--port", type=int, default=8097)
    sp.add_argument("--rate", type=float, default=1.0, help="playback rate (packets per 0.25 s at 1)")
    sp.add_argument("--cache", type=Path, default=None, help="cache directory (default: a new temporary one)")
    args = ap.parse_args(argv)
    if args.host not in LOCAL_HOSTS:
        ap.error(f"--host {args.host}: refused; the declared profile serves the private tier on "
                 f"{' or '.join(LOCAL_HOSTS)} only")
    decl = json.loads(args.chain.read_text())
    faults = declaration_faults(decl)
    if faults:
        ap.error(f"{args.chain}: " + "; ".join(faults))
    live = Declared(args.cache or Path(tempfile.mkdtemp(prefix="radiolab-declared-")), decl)
    try:
        live.open_capture(args.captures, play=args.play)
    except (NotImplementedError, ValueError) as e:            # no reader, a refused capture, an unknown play
        ap.error(str(e))
    from ..views.server import serve
    serve(live.factory, args.host, args.port, args.rate, control=live.control, loop=True, next_run=live.next_run,
          notes=live.RELEASE_NOTES is not None)          # no notes apply: no /api/release, so no panel to open
    return 0


if __name__ == "__main__":                 # run the package's module, so declared_capture shares this one
    from radiolab.flow.declared import main as _main
    raise SystemExit(_main())
