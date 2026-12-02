#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

trunk build --release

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

modules=(dist/*_bg.wasm)
if (( ${#modules[@]} != 1 )); then
    echo "Expected one Trunk *_bg.wasm module in dist." >&2
    exit 1
fi
module=${modules[0]}
scratch=$(mktemp -d dist/.wasm-release.XXXXXX)
trap 'rm -rf -- "$scratch"' EXIT

"$wasm_opt" -Oz --enable-bulk-memory --enable-nontrapping-float-to-int \
    --enable-mutable-globals --enable-sign-ext --strip-debug --strip-producers \
    "$module" -o "$scratch/optimized.wasm"

# Trunk fingerprints and integrity-checks the pre-optimization bytes. Publish
# the new module before atomically switching the HTML preload and init URL.
module=$(python3 - "$module" "$scratch" <<'PY'
import base64
import hashlib
import re
import sys
from pathlib import Path

old, scratch = map(Path, sys.argv[1:])
optimized = scratch / "optimized.wasm"
index = old.parent / "index.html"
html = index.read_text()
digest = hashlib.sha384(optimized.read_bytes())
stem, count = re.subn(r"-[0-9a-f]+_bg$", "", old.stem)
if not count or old.name not in html:
    sys.exit("Cannot locate Trunk's fingerprinted WASM reference in index.html")

def integrity(digest):
    return "sha384-" + base64.b64encode(digest.digest()).decode("ascii")

new = old.with_name(f"{stem}-{digest.hexdigest()[:16]}_bg.wasm")
old_sri = integrity(hashlib.sha384(old.read_bytes()))
if old_sri not in html:
    sys.exit("Cannot locate Trunk's WASM preload integrity in index.html")
updated = html.replace(old.name, new.name).replace(old_sri, integrity(digest))
updated_index = scratch / "index.html"
updated_index.write_text(updated)
optimized.replace(new)
updated_index.replace(index)
if old != new:
    old.unlink()
print(new)
PY
)

raw=$(wc -c < "$module")
gzip_size=$(gzip -9nc "$module" | wc -c)
brotli_size=$(brotli -q 11 -c "$module" | wc -c)
printf '%s: %d bytes raw, %d bytes gzip-9, %d bytes brotli-11\n' \
    "$module" "$raw" "$gzip_size" "$brotli_size"
PYTHONDONTWRITEBYTECODE=1 python3 tools/verify_wasm_bundle.py --dist dist
