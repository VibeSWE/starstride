"""Check the playable build's asset references and browser configuration."""

import json
import re
import sys
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "assets"
REFERENCE = re.compile(r'"(audio/[^"\n]+?\.ogg|models/[^"\n]+?\.glb|ui/[^"\n]+?\.png|fonts/[^"\n]+?\.ttf)"')
CANVAS_ID = "starstride-canvas"


class CanvasFinder(HTMLParser):
    found = False
    copies_web = False
    links_controls = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "link" and attrs.get("rel") == "copy-dir" and "data-trunk" in attrs and attrs.get("href") == "web":
            self.copies_web = True
        if tag == "link" and attrs.get("rel") == "stylesheet" and attrs.get("href") == "web/touch.css":
            self.links_controls = True
        if tag == "canvas" and attrs.get("id") == CANVAS_ID:
            self.found = True


def ascii_errors(value, origin):
    if isinstance(value, str) and not value.isascii():
        glyphs = sorted({f"U+{ord(char):04X}" for char in value if not char.isascii()})
        yield f"{origin}: non-ASCII text ({', '.join(glyphs)})"
    elif isinstance(value, dict):
        for key, child in value.items():
            yield from ascii_errors(child, f"{origin}.{key}")
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from ascii_errors(child, f"{origin}[{index}]")


def main():
    errors = []
    verified = set()

    def check_asset(value, origin):
        if isinstance(value, str) and value:
            path = ASSETS / value
            if path.resolve().is_relative_to(ASSETS) and path.is_file():
                verified.add(path)
                return
        errors.append(f"{origin}: invalid or missing asset {value!r}")

    sources = sorted((ROOT / "src/game").glob("*.rs"))
    if not sources:
        errors.append("src/game: no Rust sources found")
    sources.append(ROOT / "src/mechanics/juice.rs")
    references = 0
    for source in sources:
        for line_no, line in enumerate(source.read_text().splitlines(), 1):
            for value in REFERENCE.findall(line):
                references += 1
                check_asset(value, f"{source.relative_to(ROOT)}:{line_no}")

    catalogs = {}
    for path in sorted((ASSETS / "data").glob("*.json")):
        try:
            catalogs[path.stem] = json.loads(path.read_text())
            errors.extend(ascii_errors(catalogs[path.stem], path.name))
        except ValueError as error:
            errors.append(f"{path.name}: {error}")

    machine_ids = set()
    free_run_count = 0
    for name in ("machines", "characters", "tracks"):
        catalog = catalogs.get(name)
        rows = catalog.get(name) if isinstance(catalog, dict) else None
        if not isinstance(rows, list) or not rows:
            errors.append(f"{name}.json: expected a nonempty {name} array")
            continue
        for i, row in enumerate(rows):
            origin = f"{name}.json {name}[{i}]"
            if not isinstance(row, dict):
                errors.append(f"{origin}: expected an object")
                continue
            check_asset(row.get("model"), origin)
            if name == "tracks" and row.get("id") == "sunport_free_run":
                free_run_count += 1
                if row.get("mode") != "free_run":
                    errors.append(f"{origin}: sunport_free_run must use free_run mode")
                if row.get("model") != "models/tracks/sunport_city.glb":
                    errors.append(f"{origin}: sunport_free_run must use the shared Sunport model")
            if name == "machines" and isinstance(row.get("id"), str):
                machine_ids.add(row["id"])
            if name == "characters":
                favorite = row.get("favorite_machine")
                if not isinstance(favorite, str) or favorite not in machine_ids:
                    errors.append(f"{origin}: unknown favorite_machine {favorite!r}")

    if free_run_count != 1:
        errors.append(f"tracks.json: expected one sunport_free_run track, found {free_run_count}")

    lib = (ROOT / "src/lib.rs").read_text()
    if not re.search(r"\bmeta_check\s*:\s*AssetMetaCheck::Never\b", lib):
        errors.append("src/lib.rs: missing AssetMetaCheck::Never configuration")
    if not re.search(r'\bcanvas\s*:\s*Some\(\s*"#' + CANVAS_ID + '"', lib):
        errors.append(f"src/lib.rs: missing canvas selector #{CANVAS_ID}")
    finder = CanvasFinder()
    finder.feed((ROOT / "index.html").read_text())
    finder.close()
    if not finder.found:
        errors.append(f"index.html: missing canvas with id {CANVAS_ID}")
    if not (finder.copies_web and finder.links_controls):
        errors.append("index.html must copy web/ and load web/touch.css")
    for name in ("device.js", "touch.css", "touch.js", "controls.js", "view.js"):
        path = ROOT / "web" / name
        if not path.is_file() or not path.stat().st_size:
            errors.append(f"Missing or empty web/{name}")

    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1

    counts = Counter(path.suffix for path in verified)
    print("Verified            Count")
    for label, count in (("GLBs", counts[".glb"]), ("OGGs", counts[".ogg"]),
                         ("UI PNGs", counts[".png"]), ("Fonts", counts[".ttf"]),
                         ("JSONs", len(catalogs)),
                         ("Source references", references)):
        print(f"{label:<18} {count:>6}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
