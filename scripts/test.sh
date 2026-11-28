#!/bin/bash
# Run the integration tests in WSL/Linux (Home Assistant does not run on Windows).
# One-time setup: see "Running the tests" in README.md.
cd "$(dirname "$0")/.." || exit 1
exec ~/.cloudhawk-ha/bin/python -m pytest -p no:cacheprovider "$@"
