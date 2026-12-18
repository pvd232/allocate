#!/usr/bin/env bash
# Keep the Python cache and its verification identical across both recipes.
set -euo pipefail
bash check_python.sh "$@"
if [[ ${1:-verify} == seed ]]; then
    python3 -IB tunnel_tools.py install "$2/tunnel"
else
    python3 -IB tunnel_tools.py claim "$PWD/tunnel"
fi
