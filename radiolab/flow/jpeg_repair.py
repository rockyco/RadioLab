# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""A JPEG from the parts of it that arrived: the bands of the picture whose bytes are missing are drawn grey.

A JPEG written with restart markers is a header and numbered bands, each coded on its own. A receiver that has the header
and some of the bands can draw those; for each band with a byte missing this writes a flat one of the same length in
its place, from the picture's own code tables. Only received bytes are used: nothing is taken from the original.

A marker says its band's number modulo 8 only. Across a gap a band is drawn only when its number is certain: the one
numbering that fits every marker received, the bands the missing bytes could hold at most, and the picture's end when it
arrived. A band that could stand in two places stays grey, although its bytes are there.
"""
from __future__ import annotations


def _tables(head: bytes) -> dict | None:
    """What the header says: size in blocks (MCU), blocks a band, the Huffman codes the flat band needs."""
    i, dht, dri, comps, size = 2, {}, 0, [], None
    while i + 4 <= len(head):
        if head[i] != 0xFF:
            return None
        kind, n = head[i + 1], int.from_bytes(head[i + 2:i + 4], "big")
        if i + 2 + n > len(head):
            return None                      # cut inside a table: the header is not all there
        seg = head[i + 4:i + 2 + n]
        if kind == 0xC4:
            while seg:
                counts, code, k, codes = seg[1:17], 0, 17, {}
                for bits, c in enumerate(counts, 1):
                    for _ in range(c):
                        codes[seg[k]] = (code, bits)
                        code, k = code + 1, k + 1
                    code <<= 1
                dht[seg[0]], seg = codes, seg[k:]
        elif kind == 0xDD:
            dri = int.from_bytes(seg[:2], "big")
        elif kind == 0xC0:
            size = int.from_bytes(seg[3:5], "big"), int.from_bytes(seg[1:3], "big")
            comps = [(seg[6 + 3 * c], seg[7 + 3 * c] >> 4, seg[7 + 3 * c] & 15) for c in range(seg[5])]
        elif kind == 0xDA:
            use = {seg[1 + 2 * c]: seg[2 + 2 * c] for c in range(seg[0])}
            if not (dri and size and comps):
                return None
            h, v = max(c[1] for c in comps), max(c[2] for c in comps)
            across, down = -(-size[0] // (8 * h)), -(-size[1] // (8 * v))
            unit, least = "", 0                  # least: no unit of this picture is coded in fewer bits
            for name, a, b in comps:
                dcs, acs = dht[use[name] >> 4], dht[16 | use[name] & 15]
                least += (min(n + s for s, (_, n) in dcs.items()) + min(n + (s & 15) for s, (_, n) in acs.items())) * (a * b)
                (dc, dn), (ac, an) = dht[use[name] >> 4][0], dht[16 | use[name] & 15][0]
                unit += (format(dc, f"0{dn}b") + format(ac, f"0{an}b")) * (a * b)
            return {"scan": i + 2 + n, "band": dri, "units": across * down, "unit": unit, "least": least}
        i += 2 + n
    return None


def _flat(unit: str, units: int) -> bytes:
    bits = unit * units
    bits += "1" * (-len(bits) % 8)
    return int(bits, 2).to_bytes(len(bits) // 8, "big").replace(b"\xff", b"\xff\x00")


def _runs(data: bytes, have: bytes, t: dict) -> list[dict]:
    """The markers received, in runs with no byte missing inside: within one the numbers count up by one. Each run has
    ``mod`` (its first marker's number modulo 8; the picture's start is band 0), ``marks`` (how many), ``bands`` (where the
    bands between them lie), ``room`` (the most markers the gap before it can hide) and ``end`` (it reaches the picture's end). When the end arrived
    and the last band's own marker did not, that band is a run of its own, ``mod`` None: it may have begun before the gap."""
    least = t["least"] * t["band"] // 8                  # bytes: no whole band is shorter
    runs, at, room, gap = [{"mod": 0, "marks": 1, "bands": [], "room": 0, "end": False, "from": t["scan"]}], t["scan"], 0, False
    while at < len(data):
        if not have[at]:
            to = have.find(b"\1", at)
            to = len(data) if to < 0 else to
            # e markers with a byte in here: e - 1 whole bands between them, the outer two markers perhaps half outside
            room, gap, at = room + (to - at + 2 + least) // (least + 2), True, to
        elif data[at] == 0xFF and at + 1 < len(data) and have[at + 1]:
            kind = data[at + 1]
            if 0xD0 <= kind <= 0xD7:
                if gap:
                    runs.append({"mod": (kind - 0xD0 + 1) % 8, "marks": 1, "bands": [], "room": room, "end": False})
                    room, gap = 0, False
                else:
                    runs[-1]["bands"].append((runs[-1]["from"], at))
                    runs[-1]["marks"] += 1
                runs[-1]["from"] = at + 2
            elif kind == 0xD9 and at + 2 == len(data):
                if gap:                                   # the end is there, the last band's start is not
                    runs.append({"mod": None, "marks": 1, "bands": [], "room": room - 1, "end": True})
                    room = 0
                else:
                    runs[-1]["bands"].append((runs[-1]["from"], at))
                    runs[-1]["end"] = True
            at += 2
        else:
            at += 1
    runs[-1]["after"] = room if gap or not runs[-1]["end"] else 0
    return runs


def _placed(runs: list[dict], count: int) -> list[tuple[dict, int]]:
    """The runs whose first band can have one number only, given all the others, with that number."""
    def fits(r, k):
        return (r["mod"] is None or k % 8 == r["mod"]) and (k + r["marks"] == count if r["end"] else k + r["marks"] <= count)

    def after(r, k, nxt):                                # the numbers ``nxt`` may start with when ``r`` starts with ``k``
        k += r["marks"]
        return range(k - (nxt["mod"] is None), k + nxt["room"] + 1)

    ways = [{0} if fits(runs[0], 0) else set()]
    for r, nxt in zip(runs, runs[1:]):                   # from the start: every number that some numbering leads to
        ways.append({n for k in ways[-1] for n in after(r, k, nxt) if fits(nxt, n)})
    if not runs[-1]["end"]:                              # the bands still to come must fit in what is lost at the end
        ways[-1] = {k for k in ways[-1] if count - k - runs[-1]["marks"] <= runs[-1]["after"]}
    for i in range(len(runs) - 2, -1, -1):               # and back: only those that some numbering leads on from
        ways[i] = {k for k in ways[i] if not ways[i + 1].isdisjoint(after(runs[i], k, runs[i + 1]))}
    return [(r, *w) for r, w in zip(runs, ways) if len(w) == 1]


def repair(parts: list[bytes | None], sizes: list[int]) -> bytes | None:
    """A whole JPEG from ``parts`` (None where one is missing, ``sizes`` their lengths), or None when the header is not
    all there or the picture has no restart markers."""
    head = b""
    for p in parts:
        if p is None:
            break
        head += p
    t = _tables(head)
    if t is None:
        return None
    count = -(-t["units"] // t["band"])
    data = b"".join(p if p is not None else bytes(n) for p, n in zip(parts, sizes))
    have = b"".join(b"\1" * n if p is not None else bytes(n) for p, n in zip(parts, sizes))
    bands: list[bytes | None] = [None] * count
    for run, k in _placed(_runs(data, have, t), count):
        for n, (a, b) in enumerate(run["bands"]):
            bands[k + n] = data[a:b]
    out = data[:t["scan"]]
    for k, b in enumerate(bands):
        left = min(t["band"], t["units"] - k * t["band"])
        out += (b if b is not None else _flat(t["unit"], left)) + (bytes([0xFF, 0xD0 + k % 8]) if k < count - 1 else b"\xff\xd9")
    return out
