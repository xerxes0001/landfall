#!/data/data/com.termux/files/usr/bin/sh
# Run the landfall web app on an Android phone with Termux.
# Install Termux from F-Droid, clone this repository, then run:
#   sh scripts/serve-termux.sh
# and open http://127.0.0.1:8000 in this phone's browser.
set -eu
cd "$(dirname "$0")/.."

# pydantic-core is built from source on Termux, so the Rust toolchain matters
# on a fresh install.
pkg install -y python rust clang make openssl libffi

python -m pip install --quiet -e .

if [ ! -f .env ]; then
    cp .env.example .env
    echo "Created .env - add GITHUB_TOKEN, or tick Anonymous in the web form."
fi

echo "Open http://127.0.0.1:8000 in this phone's browser."
echo "Tick 'Skip local model' in the form when Ollama is not running on the phone."
exec python -m landfall serve "$@"
