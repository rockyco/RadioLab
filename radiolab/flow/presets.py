# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""Vetted preset chains: a profile's own chain files, offered by name (radiolab.flow.live, PRESETS).

A preset file is a chain (radiolab.chain/1: schema, title, blocks, edges) with these fields besides:

    description   one line: what the chain shows (the page's tooltip)
    settings      {block: {knob: value}}: the profile knobs it runs at beyond its blocks' params (optional)
    digest        Live.run_digest() of its run from the profile's start values: the run that vetted it; a run under
                  another input recipe or model edition is pinned as digest_<recipe>, digest_<edition> or
                  digest_<recipe>_<edition> (expected), an edition's only where its run differs from the profile's own
    order         its place in the list (optional; then by name)

A client names a preset; the name is matched against the server's own file names alone, never read as a path.
"""
from __future__ import annotations

import json
from pathlib import Path

META = ("description", "settings", "digest", "order")


def index(directory: Path, prefix: str) -> dict[str, Path]:
    """{name: file}: each ``<prefix><name>.json`` in ``directory``, in name order."""
    return {p.stem[len(prefix):]: p for p in sorted(Path(directory).glob(f"{prefix}*.json"))}


def load(path: Path) -> dict:
    return json.loads(Path(path).read_text())


def chain_of(preset: dict) -> dict:
    """The chain a preset runs: the file without its preset fields."""
    return {k: v for k, v in preset.items() if k not in META}


def expected(preset: dict, recipe: str = "model", edition: str | None = None) -> str | None:
    """The digest a run under ``recipe`` (``model``: the profile's own input) and model ``edition`` (None: the
    profile's own) is vetted against: the edition's pin where the file records one, else the recipe's."""
    key = "digest" if recipe == "model" else f"digest_{recipe}"
    return preset.get(f"{key}_{edition}", preset.get(key)) if edition else preset.get(key)


def listing(files: dict[str, Path], default_chain: dict | None = None) -> list[dict]:
    """[{name, title, description, digest, default}] of ``files`` (index), in their order; ``default`` marks the
    preset that is ``default_chain`` itself (its blocks and edges, no settings): the page names the start by it."""
    loaded = {n: load(f) for n, f in files.items()}
    return [entry(n, p, default_chain)
            for n, p in sorted(loaded.items(), key=lambda np_: (np_[1].get("order", 1 << 30), np_[0]))]


def is_chain(preset: dict, chain: dict | None) -> bool:
    """The preset runs ``chain`` as it is: the same blocks and edges, and no settings of its own."""
    return chain is not None and not preset.get("settings") and all(preset.get(k) == chain.get(k)
                                                                     for k in ("blocks", "edges"))


def entry(name: str, preset: dict, default_chain: dict | None = None) -> dict:
    return {"name": name, "title": preset.get("title", name), "description": preset.get("description", ""),
            "digest": preset.get("digest"), "default": is_chain(preset, default_chain)}


def settings_faults(settings, values: dict) -> list[str]:
    """The settings that name no knob of the profile's values (a preset file's own fault, refused before it runs)."""
    if not isinstance(settings, dict):
        return ["settings is an object {block: {knob: value}}"]
    return [f"settings {b}.{k}: no such knob" for b, kv in settings.items()
            for k in (kv if isinstance(kv, dict) else {"(not an object)": 0}) if k not in values.get(b, {})]
