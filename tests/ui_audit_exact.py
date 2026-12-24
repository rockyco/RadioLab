# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""What a knob changes, read exactly: the first run after a set, from its first packet and with the averages started afresh,
is the same messages every time (the seed the loop moves on is pinned first). So a knob is read at its two values, twice
each: old, new, old, new. A view that repeats itself at both and differs between them is the knob's doing and nothing
else's; it counts only at or after the knob's block, or among the views a view setting names. Nothing here is a threshold."""
import json
import time

FAST = 40            # the playing speed while a run is read (a public server holds it to its own top)
WAIT_S = 300         # one run at the longest: computed, then played


def by_view(run, blocks=None, views=None):
    """{(block, view, series): {packet: [keys]}} of one run's messages, of ``blocks`` and ``views`` alone where given."""
    out = {}
    for m in run:
        if (blocks is None or m["block"] in blocks) and (views is None or m["view"] in views):
            out.setdefault((m["block"], m["view"], m["series"]), {}).setdefault(m["packet"], []).append(m["key"])
    return out


def named(v):
    return f"{v[0]}.{v[1]}" + ("" if v[2] is None else f"#{v[2]}")


def moved(old, new, old2=None, new2=None, blocks=None, views=None):
    """(what the knob changed or "", the views that differ but do not repeat themselves). Two runs alone say only
    whether a second pair is worth reading: their differences are all named as not repeated."""
    a, b = by_view(old, blocks, views), by_view(new, blocks, views)
    differ = [v for v in sorted({*a, *b}, key=str) if a.get(v) != b.get(v)]
    if old2 is None:
        return "", [named(v) for v in differ]
    a2, b2 = by_view(old2, blocks, views), by_view(new2, blocks, views)
    sure = [v for v in differ if a.get(v) == a2.get(v) and b.get(v) == b2.get(v)]
    if not sure:
        return "", [named(v) for v in differ]
    v = sure[0]
    pa, pb = a.get(v, {}), b.get(v, {})
    n = sum(pa.get(p) != pb.get(p) for p in {*pa, *pb})
    return f"{named(v)}: {n} of {len({*pa, *pb})} packet(s) differ" + (f", and {len(sure) - 1} more view(s)" if len(sure) > 1 else ""), \
        [named(v) for v in differ if v not in sure]


class Reader:
    """Reads runs through the page: its own commands, its own socket, nothing drawn meanwhile (``__sw.reading``)."""

    def __init__(self, js, spec):
        self.js = js
        self.loop = next(((b["name"], k["name"], k["value"]) for b in spec["blocks"] for k in b["knobs"] if k.get("loop")), None)

    def _set(self, block, name, value):
        """Set it and return the server's answer; one put off (its limit of changes) goes again."""
        end = time.monotonic() + WAIT_S
        while time.monotonic() < end:
            n = self.js("__sw.statuses.length")
            self.js(f"setKnob({json.dumps(block)}, {json.dumps(name)}, {json.dumps(value)}); true")
            while time.monotonic() < end:
                got = json.loads(self.js(f"JSON.stringify(__sw.statuses.slice({n}).filter((s) => s.state !== 'processing'))"))
                if got:
                    break
                time.sleep(0.1)
            if not got or not got[0].get("later"):
                return got[0] if got else None
            time.sleep(3)
        return None

    def run(self, block, name, value):
        """(the first run at ``value``, "") or (None, why it could not be read)."""
        self.js("__sw.runs.length = 0; __sw.reading.on = true; true")
        try:
            sets = [(block, name, value)]
            if self.loop and self.loop[:2] != (block, name):
                sets.insert(0, self.loop)                          # the same packets each time
            for s in sets:
                a = self._set(*s)
                if a is None or a["state"] == "refused":
                    return None, f"{s[1]}={s[2]}: " + ("no answer" if a is None else a["message"])
            n = self.js("__sw.statuses.length")
            self.js(f"if ($('#play').getAttribute('aria-pressed') === 'true') $('#play').click(); send({{cmd: 'rate', value: {FAST}}}); true")
            end = time.monotonic() + WAIT_S
            while time.monotonic() < end:
                got = self.js(f"(() => {{ const i = __sw.runs.findIndex((r) => r.after >= {n}); "
                              "return i >= 0 && i + 1 < __sw.runs.length ? JSON.stringify(__sw.runs[i].ms) : null; })()")
                if got:
                    return json.loads(got), ""
                time.sleep(0.1)
            return None, f"its run did not end in {WAIT_S} s"
        finally:
            self.js("__sw.reading.on = false; __sw.runs.length = 0; send({cmd: 'rate', value: $('#speed').value}); true")

    def judge(self, block, name, old, new, views=None):
        """(what changed or "", the views that differ but do not repeat, why it could not be measured or ""). The knob is
        left at ``new``."""
        blocks = None if block == "views" else set(json.loads(self.js(f"JSON.stringify(Graph.downstream({json.dumps(block)}))")))
        runs = []
        for value in (old, new, old, new):
            run, why = self.run(block, name, value)
            if run is None:
                return "", [], why
            if not run:
                return "", [], f"{name}={value}: a run of no messages"
            runs.append(run)
            if len(runs) == 2 and not moved(*runs, blocks=blocks, views=views)[1]:
                return "", [], ""                                  # the same messages at both values
        return *moved(*runs, blocks=blocks, views=views), ""
