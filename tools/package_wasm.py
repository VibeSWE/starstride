#!/usr/bin/env python3
"""Publish the two optimized Trunk outputs behind one device-selecting loader."""

import argparse
import base64
import hashlib
import json
import re
import shutil
import subprocess
from html import escape
from pathlib import Path


def integrity(digest):
    return "sha384-" + base64.b64encode(digest.digest()).decode("ascii")


def only(directory, pattern):
    files = list(directory.glob(pattern))
    if len(files) != 1:
        raise ValueError(f"Expected one Trunk {pattern} in {directory}")
    return files[0]


def optimize(tool, source, dest, variant):
    module = only(source, "*_bg.wasm")
    bindings = only(source, "*.js")
    optimized = source / "optimized.wasm"
    subprocess.run([
        tool, "-Oz", "--enable-bulk-memory", "--enable-nontrapping-float-to-int",
        "--enable-mutable-globals", "--enable-sign-ext", "--strip-debug",
        "--strip-producers", module, "-o", optimized,
    ], check=True)

    # Trunk hashes the input to wasm-opt. Cache and verify the published bytes.
    digest = hashlib.sha384(optimized.read_bytes())
    wasm = dest / f"starstride-{variant}-{digest.hexdigest()[:16]}_bg.wasm"
    optimized.replace(wasm)
    module.unlink()
    if source != dest:
        shutil.copyfile(bindings, dest / bindings.name)
    return {
        "js": "./" + bindings.name,
        "jsIntegrity": integrity(hashlib.sha384(bindings.read_bytes())),
        "wasm": "./" + wasm.name,
        "wasmIntegrity": integrity(digest),
    }


def preview_hints(dist):
    """Overlap the initial preview with the engine. Leave missing art to the fallback."""
    assets = dist / "assets"

    def catalog(name):
        return json.loads((assets / "data" / f"{name}.json").read_text(encoding="utf-8"))

    # GameData::load_embedded selects the first entry from each catalog.
    track = catalog("tracks")["tracks"][0]
    sky = catalog("lighting")[track["id"]]["sky"]
    models = [track["model"], sky, catalog("machines")["machines"][0]["model"],
              catalog("characters")["characters"][0]["model"]]
    for name in models:
        path = assets / name
        if path.is_file() and path.resolve().is_relative_to(assets.resolve()):
            url = escape(path.relative_to(dist).as_posix())
            yield f'<link rel="preload" as="fetch" href="{url}" crossorigin="anonymous" fetchpriority="low" />'


def package(dist, touch, tool):
    index = dist / "index.html"
    html = index.read_text(encoding="utf-8")
    # With inject_scripts=false Trunk leaves the rust link in place.
    markers = re.findall(r'<link\b[^>]*\brel="rust"[^>]*>', html)
    if len(markers) != 1 or "_bg.wasm" in html:
        raise ValueError("Use the release Trunk configuration without automatic engine injection")
    engines = {name: optimize(tool, source, dist, name)
               for name, source in (("desktop", dist), ("touch", touch))}
    template = Path(__file__).with_name("release_loader.html").read_text(encoding="utf-8")
    loader = template.replace("__ENGINES__", json.dumps(engines, separators=(",", ":")))
    startup = "\n".join([loader, *preview_hints(dist)])
    index.write_text(html.replace(markers[0], startup), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dist", type=Path)
    parser.add_argument("touch", type=Path)
    parser.add_argument("wasm_opt")
    args = parser.parse_args()
    package(args.dist, args.touch, args.wasm_opt)
