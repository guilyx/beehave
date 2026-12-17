"""Regenerate the screenshots of the HTML viewer shown at the top of the README.

The page is what ``beehave graph examples/aerial/drone_mission.xml -c
examples/beehave.yaml -f html`` writes. It is opened from disk in headless
Chromium, driven through ``window.beehaveViewer`` to the middle of a flight
(armed, taken off, flying to the survey point), and captured in the light and
the dark theme.

Playwright and Pillow are not dependencies of Beehave; install them first::

    pip install playwright pillow && playwright install chromium
    PYTHONPATH=src python3 scripts/readme_hero.py
"""

from __future__ import annotations

import importlib
import io
import sys
import tempfile
from pathlib import Path

import beehave
from beehave.config import load_config

ROOT = Path(__file__).resolve().parent.parent
EXAMPLES = ROOT / "examples"
TARGET_DIR = ROOT / "docs" / "assets" / "readme"

# CSS pixels; the picture is twice as wide (device scale factor 2).
WIDTH = 880
SCALE = 2
# The run so far: (action id, status), in order. `a4` is FlyToWaypoint.
EVENTS = [
    ("a2", "running"),
    ("a2", "success"),
    ("a3", "running"),
    ("a3", "success"),
    ("a4", "running"),
]
COLOURS = 128


def _page() -> str:
    config = load_config(EXAMPLES / "beehave.yaml")
    graph = beehave.analyze(EXAMPLES / "aerial" / "drone_mission.xml", config=config).graph
    return beehave.to_html(graph)


def main() -> int:
    """Write ``viewer-light.png`` and ``viewer-dark.png`` under ``docs/assets/readme/``."""
    # Imported by name: neither is installed where mypy checks this folder.
    try:
        image_module = importlib.import_module("PIL.Image")
        sync_playwright = importlib.import_module("playwright.sync_api").sync_playwright
    except ImportError as error:
        print(f"{error}: pip install playwright pillow", file=sys.stderr)
        return 1

    TARGET_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as folder, sync_playwright() as playwright:
        source = Path(folder) / "mission.html"
        source.write_text(_page(), encoding="utf-8")
        browser = playwright.chromium.launch()
        for theme in ("light", "dark"):
            # Reduced motion: the ring around the running action does not pulse, so
            # two runs give the same picture.
            tab = browser.new_page(
                viewport={"width": WIDTH, "height": 600},
                device_scale_factor=SCALE,
                reduced_motion="reduce",
            )
            tab.goto(source.as_uri())
            tab.evaluate("theme => document.documentElement.dataset.theme = theme", theme)
            for action, status in EVENTS:
                applied = tab.evaluate(
                    "event => window.beehaveViewer.setStatus(event)",
                    {"action": action, "status": status},
                )
                if not applied:
                    print(f"the viewer refused {action} {status}", file=sys.stderr)
                    return 1
            shot = tab.screenshot(full_page=True)
            tab.close()
            # A flat drawing: a small palette loses nothing and a third of the bytes.
            image = image_module.open(io.BytesIO(shot)).convert("RGB")
            target = TARGET_DIR / f"viewer-{theme}.png"
            image.quantize(COLOURS, dither=0).save(target, optimize=True)
            print(f"{target.relative_to(ROOT)}: {image.width}x{image.height}")
        browser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
