#!/usr/bin/env python3
"""Smoke-test a deployed Starstride web instance using HTTP GET requests."""

import argparse
import base64
import hashlib
import json
import gzip
from html.parser import HTMLParser
from http.client import HTTPException
import math
import re
from time import perf_counter
from urllib.parse import urljoin, urlsplit
from urllib.request import Request, urlopen
import zlib


class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.canvas = False
        self.script = False
        self.base = None
        self.refs = {}
        self.integrity = {}

    def reference(self, value):
        path = urlsplit(value).path.lower()
        for kind in ("wasm", "js"):
            if path.endswith("." + kind):
                self.refs.setdefault(kind, value)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "canvas" and attrs.get("id") == "starstride-canvas":
            self.canvas = True
        if tag == "base" and self.base is None:
            self.base = attrs.get("href")
        if tag == "script":
            self.script = attrs.get("id") or True
        if tag in ("link", "script"):
            self.reference(attrs.get("href" if tag == "link" else "src") or "")

    def handle_endtag(self, tag):
        if tag == "script":
            self.script = False

    def handle_data(self, data):
        if self.script == "engines":
            engines = json.loads(data)
            for name, prefix in (("desktop", ""), ("touch", "touch-")):
                for kind in ("wasm", "js"):
                    self.refs[prefix + kind] = engines[name][kind]
                    self.integrity[prefix + kind] = engines[name][kind + "Integrity"]
        elif self.script:
            for ref in re.findall(r"""["']([^"'\s]+\.(?:js|wasm)(?:[?#][^"'\s]*)?)["']""", data):
                self.reference(ref)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True)
    parser.add_argument("--timeout", type=float, default=10, metavar="SECONDS")
    args = parser.parse_args()
    site = urlsplit(args.url)
    if site.scheme not in ("http", "https") or not site.hostname or site.query or site.fragment:
        parser.error("--url must be an HTTP(S) base URL without a query or fragment")
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        parser.error("--timeout must be positive and finite")

    root = args.url.rstrip("/") + "/"
    assets = {}
    integrity = {}
    passed = True
    print(f"{'CHECK':<10} {'RESULT':<6} {'BYTES':>10} {'MS':>8}  DETAIL")
    for kind, path in (
        ("health", "healthz"), ("page", ""), ("wasm", None), ("js", None),
        ("touch-wasm", None), ("touch-js", None),
        ("model", "assets/models/machines/sky_chariot.glb"),
        ("audio", "assets/audio/perfect_landing.ogg"),
    ):
        if kind.startswith("touch-") and not integrity:
            continue  # A standard Trunk build has one universal engine.
        start = perf_counter()
        size = "-"
        result, detail = "PASS", ""
        try:
            url = assets.get(kind) if path is None else urljoin(root, path)
            require(url, f"no .{kind} reference in HTML")
            require(urlsplit(url).scheme in ("http", "https"), "expected HTTP(S) reference")
            request = Request(url, headers={"Accept-Encoding": "gzip"})
            with urlopen(request, timeout=args.timeout) as response:
                require(response.status == 200, f"HTTP {response.status}")
                mime = response.headers.get_content_type()
                body = response.read()
                size = str(len(body))
                if response.headers.get("Content-Encoding", "").lower() == "gzip":
                    body = gzip.decompress(body)
                if kind in integrity:
                    digest = base64.b64encode(hashlib.sha384(body).digest()).decode("ascii")
                    require(integrity[kind] == "sha384-" + digest, "integrity mismatch")
                if kind == "page":
                    page = Page()
                    page.feed(body.decode(response.headers.get_content_charset() or "utf-8"))
                    page.close()
                    integrity.update(page.integrity)
                    base = urljoin(response.url, page.base or "")
                    assets.update({k: urljoin(base, ref) for k, ref in page.refs.items()})
                    require(page.canvas, "missing canvas#starstride-canvas")
                    require({"wasm", "js"} <= assets.keys(), "missing WASM or JS reference")
                elif kind in ("wasm", "touch-wasm"):
                    require(mime == "application/wasm", f"unexpected {mime}")
                    require(body.startswith(b"\x00asm"), "invalid WASM signature")
                elif kind in ("js", "touch-js"):
                    require(body.strip(), "empty JavaScript")
                    require(mime != "text/html" and not body.lstrip().startswith(b"<"),
                            "received markup instead of JavaScript")
                elif kind == "model":
                    require(mime in ("model/gltf-binary", "application/octet-stream",
                                     "binary/octet-stream"), f"unexpected {mime}")
                    require(body.startswith(b"glTF"), "invalid GLB signature")
                elif kind == "audio":
                    require(body.startswith(b"OggS"), "invalid Ogg signature")
        except (OSError, HTTPException, ValueError, TypeError, LookupError, EOFError, zlib.error) as exc:
            passed = False
            result, detail = "FAIL", str(exc)
        ms = (perf_counter() - start) * 1000
        print(f"{kind:<10} {result:<6} {size:>10} {ms:8.1f}  {detail}".rstrip())
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
