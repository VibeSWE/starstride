#!/usr/bin/env python3
"""Audit a completed Starstride Trunk build using only the standard library."""

import argparse
import json
import os
import re
import zlib
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ("models/**/*.glb", "audio/*.ogg", "ui/*.png", "data/*.json", "fonts/*.ttf", "fonts/OFL.txt")
PRIVATE = re.compile(r"(?:/(?:home|Users)/[^/\s]+|[A-Z]:/+Users/+|file://|\b[\w.-]+\.ts\.net\b)", re.I)
LITERAL = re.compile(r"""(["'`])([^"'\s`]+?\.(?:m?js|wasm)(?:[?#][^"'\s`]*)?)\1""", re.I)


class Index(HTMLParser):
    def __init__(self):
        super().__init__()
        self.canvas = False
        self.script = False
        self.base = None
        self.refs = set()

    def handle_starttag(self, tag, attrs):
        attrs = {key: value or "" for key, value in attrs}
        if tag == "canvas" and attrs.get("id") == "starstride-canvas":
            self.canvas = True
        if tag == "base" and self.base is None:
            self.base = attrs.get("href")
        if tag == "script":
            self.script = True
            if "src" in attrs:
                self.refs.add(attrs["src"])
        if tag == "link" and {"modulepreload", "stylesheet"}.intersection(attrs.get("rel", "").lower().split()):
            self.refs.add(attrs.get("href", ""))
        for value in attrs.values():
            if re.search(r"\.wasm(?:[?#]|$)", value, re.I):
                self.refs.add(value)

    def handle_endtag(self, tag):
        if tag == "script":
            self.script = False

    def handle_data(self, data):
        if self.script:
            self.refs.update(match[2] for match in LITERAL.finditer(data))


def require_file(path, dist):
    if not path.resolve().is_relative_to(dist) or not path.is_file():
        raise ValueError("Missing or out-of-bundle file")


def audit(dist, errors, modules):
    index = Index()
    index_path = dist / "index.html"
    if not index_path.is_file():
        errors.append("Missing index.html")
        return
    require_file(index_path, dist)
    html = index_path.read_text(encoding="utf-8")
    index.feed(html)
    index.close()
    if not index.canvas:
        errors.append("Missing canvas#starstride-canvas")

    base = urljoin("/index.html", index.base or "")
    for ref in sorted(index.refs):
        url = urlsplit(urljoin(base, ref))
        path = unquote(url.path)
        if not ref or url.scheme or url.netloc or "\\" in path or ref.startswith("//"):
            errors.append("Invalid or external asset reference")
            continue
        asset = dist / path.lstrip("/")
        if not asset.resolve().is_relative_to(dist) or not asset.is_file() or not asset.stat().st_size:
            errors.append(f"Missing, empty or out-of-bundle reference: {asset.name}")

    def walk_error(error):
        raise error

    for directory, dirs, files in os.walk(dist, onerror=walk_error):
        for name in dirs + files:
            if name.endswith(".meta") or name in {".DS_Store", "__pycache__"}:
                errors.append(f"Forbidden bundle entry: {name}")
            if (Path(directory) / name).is_symlink():
                errors.append("Unexpected symbolic link in bundle")

    # Trunk copies these modules without fingerprinting. A stale file can
    # otherwise make wasm-bindgen fail on import even on a desktop browser.
    for source in sorted((ROOT / "web").glob("*")):
        if not source.is_file():
            continue
        relative = source.relative_to(ROOT)
        copy = dist / relative
        if not copy.resolve().is_relative_to(dist) or not copy.is_file() or copy.read_bytes() != source.read_bytes():
            errors.append(f"Missing or stale web file: {relative}")

    for path in [index_path, *sorted(dist.rglob("*.js"))]:
        require_file(path, dist)
        content = html if path == index_path else path.read_text(encoding="utf-8")
        if PRIVATE.search(unquote(content).replace("\\", "/")):
            errors.append(f"Private path or domain in {path.name}")

    for path in sorted(dist.glob("*.wasm")):
        require_file(path, dist)
        with path.open("rb") as stream:
            if stream.read(4) != b"\x00asm":
                errors.append(f"Invalid WebAssembly magic: {path.name}")
                continue
            stream.seek(0)
            gzip = zlib.compressobj(level=9, wbits=31)
            compressed = sum(len(gzip.compress(chunk)) for chunk in iter(lambda: stream.read(1048576), b""))
            compressed += len(gzip.flush())
        modules.append(dict(file=path.name, raw_mb=path.stat().st_size / 1e6, gzip_mb=compressed / 1e6))
    if not modules:
        errors.append("No valid WebAssembly module")

    for pattern in ASSETS:
        for source in sorted((ROOT / "assets").glob(pattern)):
            relative = source.relative_to(ROOT)
            copy = dist / relative
            if not copy.resolve().is_relative_to(dist) or not copy.is_file() or copy.stat().st_size != source.stat().st_size:
                errors.append(f"Missing or size-mismatched asset: {relative}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dist", type=Path, default=Path("dist"))
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    errors, modules = [], []
    try:
        audit(args.dist.resolve(), errors, modules)
    except (OSError, UnicodeError, ValueError, RuntimeError) as error:
        errors.append(f"Bundle inspection failed ({type(error).__name__})")
    if args.json:
        print(json.dumps(dict(passed=not errors, wasm=modules, errors=errors)))
    else:
        for module in modules:
            print("{file}: {raw_mb:.6f} MB raw, {gzip_mb:.6f} MB gzip".format(**module))
        for error in errors:
            print(error)
        print("FAIL" if errors else "PASS")
    return int(bool(errors))


if __name__ == "__main__":
    raise SystemExit(main())
