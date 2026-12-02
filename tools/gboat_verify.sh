#!/usr/bin/env bash
set -euo pipefail

install_rust=false
wasm_release=false
for arg in "$@"; do
    case "$arg" in
        --install-rust) install_rust=true ;;
        --wasm-release) wasm_release=true ;;
        *) printf 'Usage: %s [--install-rust] [--wasm-release]\n' "${0##*/}" >&2; exit 2 ;;
    esac
done

cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
export PATH="$HOME/.cargo/bin:$PATH"
export PYTHONDONTWRITEBYTECODE=1
system=$(uname -srm)
cores=$(nproc)
commit=$(git rev-parse HEAD)
printf 'System: %s\nCPU cores: %s\nCommit: %s\n' "$system" "$cores" "$commit"

if ! command -v cargo >/dev/null; then
    if [[ $install_rust == false ]]; then
        echo 'Cargo is missing. Run again with --install-rust.' >&2
        exit 1
    fi
    installer=$(mktemp)
    trap 'rm -f -- "$installer"' EXIT
    curl --proto '=https' --tlsv1.2 -fsS https://sh.rustup.rs -o "$installer"
    sh "$installer" -y --no-modify-path --profile minimal --default-toolchain stable \
        --component rustfmt --component clippy --target wasm32-unknown-unknown
fi

cargo fmt --check
cargo clippy --all-targets -- -D warnings
cargo test --lib
cargo check --target wasm32-unknown-unknown

for validator in validate_all_assets validate_mega_island validate_flight_and_hud validate_animations; do
    python3 "tools/$validator.py"
done
if [[ -f tools/validate_feel_and_perf.py ]]; then
    python3 tools/validate_feel_and_perf.py
fi
python3 tools/simulate_anim_transitions.py
if [[ -f tools/simulate_drift_and_walls.py ]]; then
    python3 tools/simulate_drift_and_walls.py
fi

if [[ $wasm_release == true ]]; then
    if command -v trunk >/dev/null; then
        trunk build --release
        find dist -type f -printf '%s bytes\t%p\n' | sort -nr
        du -sh dist
    else
        echo 'Skipping WASM release build because trunk is unavailable.'
    fi
fi

# Match signatures without printing sensitive content or filenames.
patterns=(
    '/(home|Users)/[[:alnum:]_.-]+'
    '[[:alpha:]]:\\Users\\[[:alnum:]_.-]+'
    '[[:alnum:]-]+[.]ts[.]net\b'
    '-----BEGIN ([A-Z0-9]+ )*PRIVATE KEY-----'
    '(gh[pousr]_|github_pat_|xox[baprs]-|sk-(proj-)?|tskey-[[:alpha:]]+-)[[:alnum:]_-]{16,}'
    '(AKIA|ASIA)[A-Z0-9]{16}'
    'glpat-[[:alnum:]_-]{20,}'
)
grep_args=()
for pattern in "${patterns[@]}"; do
    grep_args+=(-e "$pattern")
done
if git grep -a -E -q "${grep_args[@]}" -- .; then
    echo 'Privacy scan found a sensitive signature in tracked files.' >&2
    exit 1
else
    status=$?
    if (( status != 1 )); then exit "$status"; fi
fi
echo 'Verification passed.'
