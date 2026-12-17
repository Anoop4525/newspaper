#!/usr/bin/env bash
set -eu
cd "$(dirname "$0")/.."
python3 -m venv .venv --system-site-packages
.venv/bin/python -m pip install --disable-pip-version-check -r requirements.txt
.venv/bin/python -c 'import pymupdf, PIL, numpy; print("Munchy ready",pymupdf.VersionBind)'
test -s assets/logo.png
