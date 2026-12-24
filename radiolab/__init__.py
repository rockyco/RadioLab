# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""AlgoSilicon Radio Lab: radio flowgraphs over math, RTL and board backends."""
import json
from pathlib import Path

# The number stands in releases.json alone, so a release leaves this file as it is: the RTL gateway pins it by its hash,
# as it pins all the code it imports, and a new number is no new code.
__version__ = json.loads(Path(__file__).with_name("releases.json").read_text(encoding="utf-8"))[0]["version"]
