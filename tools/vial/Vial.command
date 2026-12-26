#!/bin/zsh
set -eu
cd "${0:A:h}"
export PATH="/opt/homebrew/bin:$HOME/.local/bin:$PATH"
exec uv run --no-project --python 3.12 --with PyQt5==5.15.11 --with hidapi --with simpleeval --with certifi python launch.py
