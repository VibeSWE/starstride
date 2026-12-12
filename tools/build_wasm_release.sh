#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

shopt -s nullglob
wasm_opt=$(command -v wasm-opt || true)
if [[ -z $wasm_opt ]]; then
    for candidate in "$HOME"/.cache/trunk/wasm-opt*/bin/wasm-opt; do
        if [[ -x $candidate ]]; then wasm_opt=$candidate; fi
    done
fi
if [[ -z $wasm_opt ]]; then
    echo "Install Binaryen (wasm-opt) or populate Trunk's wasm-opt cache." >&2
    exit 1
fi

# Keep local dependency and source paths out of panic strings in release WASM.
# Encoded flags preserve whitespace. Match the WebAssembly backend in .cargo/config.toml.
if [[ -n ${CARGO_ENCODED_RUSTFLAGS:-} ]]; then
    flags=$CARGO_ENCODED_RUSTFLAGS
else
    flags=${RUSTFLAGS:-'--cfg getrandom_backend="wasm_js"'}
    flags=${flags// /$'\x1f'}
fi
for path in "$HOME" "${CARGO_HOME:-$HOME/.cargo}" "$PWD"; do
    flags+=$'\x1f'"--remap-path-prefix=$path=."
done
export CARGO_ENCODED_RUSTFLAGS="$flags"
# Preserve target_features for wasm-bindgen. wasm-opt removes the remaining
# symbol names from each final module after binding generation.
export CARGO_PROFILE_WASM_RELEASE_STRIP=debuginfo

mkdir -p target
scratch=$(mktemp -d "$PWD/target/wasm-release.XXXXXX")
trap 'rm -rf -- "$scratch"' EXIT

# Keep the ordinary one-module Trunk workflow for local development.
trunk --config tools/Trunk.release.toml build --release --dist "$PWD/dist"
trunk --config tools/Trunk.release.toml build --release --features touch-only --dist "$scratch/touch"
python3 -B tools/package_wasm.py dist "$scratch/touch" "$wasm_opt"
python3 -B tools/verify_wasm_bundle.py --dist dist

for module in dist/*_bg.wasm; do
    raw=$(wc -c < "$module")
    gzip_size=$(gzip -9nc "$module" | wc -c)
    brotli_size=$(brotli -q 11 -c "$module" | wc -c)
    printf '%s: %d bytes raw, %d bytes gzip-9, %d bytes brotli-11\n' \
        "$module" "$raw" "$gzip_size" "$brotli_size"
done
