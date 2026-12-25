# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""Presets of settings, for a profile that runs one fixed graph (no chain files): named sets of knob values the
visitor picks by name, served on the chain presets' paths (/api/chain/presets GET, /api/chain/preset POST
{"name": ...}) so the page lists them as it lists vetted chains. Application-neutral.

A profile mixes ``SettingPresets`` in before ``Live`` and defines ``setting_presets() -> {name: {title, description,
settings, order}}``; each value is derived by the profile (from a record, a model), never typed in. A preset runs from
the profile's start values with its settings (the groups in PRESET_KEEPS kept as the visitor set them) on the math
backend, or with ``PRESET_KEEPS_BACKEND`` on the one in use; a name not among the profile's own is refused, never read as anything else.

The routes reach the visitor whatever the profile's own ``api`` serves: a class that mixes this in answers the presets'
paths first (``__init_subclass__`` wraps the ``api`` it resolves), so the server, which asks ``api`` alone, serves them
(at 06f7a31 the page's GET api/chain/presets was a 404 because the profile's ``api`` never asked ``chain_api``).
"""
from __future__ import annotations

import copy
import functools

from . import presets as PR
from .live import parse_json


class SettingPresets:
    PRESET_KEEPS_BACKEND = False      # True: a preset runs on the backend in use, not on math

    def __init_subclass__(cls, **kw):
        super().__init_subclass__(**kw)
        own = getattr(cls, "api", None)
        if getattr(own, "presets_routed", False):
            return

        @functools.wraps(own or (lambda self, method, path, query: None))
        def api(self, method: str, path: str, query: dict):
            got = self.chain_api(method, path, query)
            return got if got is not None or own is None else own(self, method, path, query)

        api.presets_routed = True
        cls.api = api

    def setting_presets(self) -> dict[str, dict]:
        return {}

    def presets(self) -> dict[str, dict]:
        return self.setting_presets()

    def chain_api(self, method: str, path: str, query: dict):
        if self.REGISTRY is not None:
            return super().chain_api(method, path, query)
        if (method, path) == ("GET", "/api/chain/kinds"):    # no registry: the page's "no editor", not a 404 it retries
            return 200, {"kinds": []}
        if (method, path) == ("GET", "/api/chain/presets"):
            sets = self.presets()
            order = sorted(sets, key=lambda n: (sets[n].get("order", 1 << 30), n))
            return 200, {"presets": [{**PR.entry(n, sets[n]), "default": not sets[n].get("settings")} for n in order],
                         "running": self.running_preset()}
        if (method, path) == ("POST", "/api/chain/preset"):
            try:
                name = parse_json(query.get("body", [""])[0]).get("name")
            except (ValueError, AttributeError) as e:
                return 400, {"state": "refused", "message": f"the body is not {{\"name\": ...}}: {e}",
                             "faults": ["the body is not a JSON object"]}
            return self.apply_preset(name)
        return None

    def running_preset(self) -> str | None:
        """The preset the running values are, derived from them (the start values with its settings, the kept groups
        and the backend aside), never remembered: a knob moved since makes it None (the page's "custom")."""
        def core(vals: dict) -> dict:
            return {b: {k: v for k, v in kv.items() if (b, k) != (self.BACKEND_BLOCK, "backend")}
                    for b, kv in vals.items() if b not in self.PRESET_KEEPS}
        sets, now = self.presets(), core(self.values)
        for name in sorted(sets, key=lambda n: (sets[n].get("order", 1 << 30), n)):
            want = copy.deepcopy(self.start_values)
            for block, kv in sets[name].get("settings", {}).items():
                want[block].update(kv)
            if core(want) == now:
                return name
        return None

    def apply_preset(self, name) -> tuple[int, dict]:
        sets = self.presets()
        if not isinstance(name, str) or name not in sets:
            msg = f"no preset {name!r}: the presets are {', '.join(sets) or 'none'}"
            return 404, {"state": "refused", "message": msg, "faults": [msg]}
        preset = sets[name]
        found = PR.settings_faults(preset.get("settings", {}), self.start_values)
        if found:
            return 400, {"state": "refused", "message": "; ".join(found), "faults": found}
        with self.lock:
            saved = (copy.deepcopy(self.values), self.graph, self.session)
            self.values = {**copy.deepcopy(self.start_values),
                           **{g: copy.deepcopy(saved[0][g]) for g in self.PRESET_KEEPS if g in saved[0]}}
            for block, kv in preset.get("settings", {}).items():
                self.values[block].update(kv)
            now = saved[0][self.BACKEND_BLOCK].get("backend", "math")
            backend = now if self.PRESET_KEEPS_BACKEND and now in self.backends() else "math"
            self.values[self.BACKEND_BLOCK]["backend"] = backend
            self.session = None
            try:
                self._build()
            except Exception as e:     # the last good run stays on screen
                self.values, self.graph, self.session = saved
                msg = self.failed("preset", e)
                return 400, {"state": "refused", "message": msg, "faults": [msg]}
        self.preset = name
        return 200, {"state": "ready", "restart": True, "preset": name, "title": preset.get("title", name),
                     "backend": backend, "keeps_backend": self.PRESET_KEEPS_BACKEND, "backends": self.backends(), "digest": self.run_digest(),
                     "settings": copy.deepcopy(preset.get("settings", {}))}
