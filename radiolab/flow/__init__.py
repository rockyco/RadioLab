# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The flowgraph demo's application-neutral core: knobs, the live session loop, the board relay.

A demo is a profile over this core (radiolab/demos/wifi_live.py is the Wi-Fi one): the profile says what its blocks
are, how a run is built from its knob values and what views it emits; the core runs the loop, the browser's commands,
the backends' switching, the board's live or recorded stream and the session header. Nothing here names an
application. See docs: the lane spec section 16 (profiles over a neutral core).
"""
