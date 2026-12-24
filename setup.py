# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AlgoSilicon Ltd
"""The packages of a plain ``pip install .``: radiolab, and beside it the page (web/) and the built-in pictures
(vectors/media/), which a clone keeps outside the package. MANIFEST.in names their files; pyproject.toml has the rest."""
from setuptools import find_namespace_packages, setup

setup(packages=[*find_namespace_packages(include=["radiolab*"]), "radiolab.web", "radiolab.media"],
      package_dir={"radiolab.web": "web", "radiolab.media": "vectors/media"},
      include_package_data=True)
