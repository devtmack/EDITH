"""Command line: python -m edith.geo photo.jpg [--note "..."] [--metadata-only] [--json]

Reads .env like the web app. With ANTHROPIC_API_KEY set this runs the agent,
which costs money per photo; --metadata-only never does.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from ..config import _load_dotenv
from .config import GeoSettings
from .pipeline import analyse


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m edith.geo", description="Locate a photo.")
    ap.add_argument("photo")
    ap.add_argument("--note", default="", help="Context for the agent")
    ap.add_argument("--metadata-only", action="store_true", help="Read the file only; no agent, no network")
    ap.add_argument("--json", action="store_true", help="Print the full report as JSON")
    a = ap.parse_args(argv)
    _load_dotenv(Path(".env"))
    geo = GeoSettings.from_env()
    if a.metadata_only:
        geo = GeoSettings(**{**geo.__dict__, "anthropic_api_key": None, "gemini_api_key": None,
                             "google_vision_key": None, "geoclip": False})
    data = Path(a.photo).read_bytes()
    rep = analyse(data, Path(a.photo).name, geo, note=a.note, run_agent=None if not a.metadata_only else False)
    if a.json:
        print(json.dumps(rep, indent=2, default=str))
        return 0
    md = rep["metadata"]
    print(f"{a.photo}: {md['width']}x{md['height']} {md['format']} {md['camera']}".rstrip())
    for c in md["clues"]:
        print("  clue:", c)
    for w in md["warnings"]:
        print("  warning:", w)
    for s in rep["skipped"]:
        print("  note:", s)
    ag = rep.get("agent") or {}
    if ag.get("summary"):
        print("\n" + ag["summary"])
    if ag.get("injection_warning"):
        print("  POSSIBLE PROMPT INJECTION:", ag["injection_warning"])
    if ag.get("error"):
        print("  agent:", ag["error"])
    for i, c in enumerate(rep["candidates"], 1):
        print(f"\n#{i} [{c['label']} {c['confidence']:.2f}] {c['place'] or ''} {c['lat']:.5f},{c['lon']:.5f} "
              f"(~{c['radius_m']:.0f} m, {c['source']})")
        if c["verified_by"]:
            print("   checked:", "; ".join(c["verified_by"]))
    if ag.get("usage"):
        u = ag["usage"]
        print(f"\n{ag.get('turns')} steps, {u['input_tokens']} in ({u['cache_read_input_tokens']} cached) / "
              f"{u['output_tokens']} out tokens")
    return 0


if __name__ == "__main__":
    sys.exit(main())
