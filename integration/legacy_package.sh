#!/bin/sh
# Build and install the reviewed compatibility candidate entirely offline.
# A fresh run directory is required; never modify accepted environments/databases.
set -eu
umask 077
cd "$(dirname "$0")/.."
name=${1:?Usage: sh integration/legacy_package.sh fresh-run-name [fresh-venv-path]}
case "$name" in ''|*[!a-zA-Z0-9_-]*) printf '%s\n' 'Use a simple fresh run name' >&2; exit 2;; esac
root=$(pwd -P)
run="$root/runtime/$name"
mkdir -p "$root/runtime"
mkdir "$run"
legacy_venv=${2:-"$run/venv"}
case "$legacy_venv" in /*) ;; *) printf '%s\n' 'The venv path must be absolute' >&2; exit 2;; esac
if [ -e "$legacy_venv" ]; then printf '%s\n' 'The venv path must be fresh' >&2; exit 2; fi
printf '%s\n' "$legacy_venv" > "$run/venv-path.txt"
python3 -I integration/prepare_trust.py
BTG_ELECTRUMX_ROOT="$root"
export BTG_ELECTRUMX_ROOT
. config/trust.env
sha256sum -c logs/artifact-sha256.txt > "$run/artifact-verification.log"
sha256sum -c logs/legacy-protocol-sha256.txt >> "$run/artifact-verification.log"
sha256sum -c logs/legacy-candidate-input-sha256.txt >> "$run/artifact-verification.log"
git clone --no-hardlinks artifacts/legacy-protocol/electrumx-2.0.1.bundle "$run/source"
git -C "$run/source" checkout --detach 39d477f31727ff95ce99694f6d8cb4a4cd7bd633
git -C "$run/source" apply --check "$root/patches/electrumx-2.0.1-btg-legacy.patch"
git -C "$run/source" apply "$root/patches/electrumx-2.0.1-btg-legacy.patch"
python3 -m venv "$legacy_venv"
env -u PIP_USE_DEPRECATED "$legacy_venv/bin/python" -m pip install --isolated --no-index --no-deps \
    --find-links artifacts/wheelhouse --require-hashes -r requirements-bootstrap.lock
"$legacy_venv/bin/python" -m pip config --site set global.use-deprecated legacy-certs
"$legacy_venv/bin/python" -m pip config --site set global.cert "$SSL_CERT_FILE"
"$legacy_venv/bin/python" -m pip --isolated install --no-index --find-links artifacts/wheelhouse -r requirements-linux.lock
SOURCE_DATE_EPOCH=$(git -C "$run/source" show -s --format=%ct HEAD)
export SOURCE_DATE_EPOCH PYTHONHASHSEED=0
mkdir "$run/wheels" "$run/wheels-repeat"
"$legacy_venv/bin/python" -m pip --isolated wheel --no-index --no-deps --no-build-isolation \
    --wheel-dir "$run/wheels" "$run/source"
"$legacy_venv/bin/python" -m pip --isolated wheel --no-index --no-deps --no-build-isolation \
    --wheel-dir "$run/wheels-repeat" "$run/source"
cmp "$run/wheels/e_x-2.0.1+btglegacy1-py3-none-any.whl" "$run/wheels-repeat/e_x-2.0.1+btglegacy1-py3-none-any.whl"
"$legacy_venv/bin/python" -m pip --isolated install --no-index --no-deps "$run/wheels/e_x-2.0.1+btglegacy1-py3-none-any.whl"
"$legacy_venv/bin/python" -m pip check
"$legacy_venv/bin/python" -I -B -c 'import electrumx; import importlib.metadata as m; assert electrumx.__version__ == "2.0.1+btglegacy1"; print(electrumx.version, electrumx.__file__, m.version("e-x"))'
sha256sum "$run/wheels/e_x-2.0.1+btglegacy1-py3-none-any.whl"
printf 'Installed candidate environment: %s\n' "$legacy_venv"
