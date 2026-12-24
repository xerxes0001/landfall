#!/bin/sh
# Start the landfall web app on macOS or Linux from this repository.
# First run creates .venv and installs landfall; later runs reuse it.
set -eu
cd "$(dirname "$0")/.."

if [ ! -x .venv/bin/python ]; then
    echo "Creating .venv and installing landfall..."
    python3 -m venv .venv
    .venv/bin/python -m pip install --quiet --upgrade pip
    .venv/bin/python -m pip install --quiet -e .
fi

if [ ! -f .env ]; then
    cp .env.example .env
    echo "Created .env - add GITHUB_TOKEN, or tick Anonymous in the web form."
fi

exec .venv/bin/python -m landfall serve "$@"
