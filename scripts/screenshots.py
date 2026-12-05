"""Render docs/*.png from the example report with headless Microsoft Edge.

Usage: python scripts/screenshots.py [--report docs/example-report.html] [--out docs]
       [--profile DIR] [--edge PATH]

Each shot uses --force-prefers-reduced-motion so the view animation does not blur the capture.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EDGE_CANDIDATES = [
    Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
    Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
]
SHOTS = [  # file name, query, view, height
    ("overview.png", "", "overview", 1300),
    ("overview-dark.png", "?theme=dark", "overview", 1300),
    ("rule-lint.png", "", "rules", 1900),
    ("diff.png", "", "diff", 1500),
    ("suggest.png", "", "suggest", 1500),
]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--report", default=str(ROOT / "docs" / "example-report.html"))
    ap.add_argument("--out", default=str(ROOT / "docs"))
    ap.add_argument("--profile", help="Edge user-data dir (default: a temp dir, removed after)")
    ap.add_argument("--edge", help="path to msedge.exe")
    args = ap.parse_args()
    edge = Path(args.edge) if args.edge else next((p for p in EDGE_CANDIDATES if p.exists()), None)
    if not edge or not edge.exists():
        raise SystemExit("Microsoft Edge not found; pass --edge")
    profile = Path(args.profile) if args.profile else Path(tempfile.mkdtemp(prefix="bank-rules-edge-"))
    report_url = Path(args.report).resolve().as_uri()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    try:
        for name, query, view, height in SHOTS:
            target = out / name
            cmd = [str(edge), "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run",
                   "--force-prefers-reduced-motion", f"--user-data-dir={profile}",
                   f"--window-size=1280,{height}", "--virtual-time-budget=3000",
                   f"--screenshot={target}", f"{report_url}{query}#{view}"]
            subprocess.run(cmd, check=True, timeout=120, capture_output=True)
            print(f"wrote {target} ({target.stat().st_size} bytes)")
    finally:
        if not args.profile:
            shutil.rmtree(profile, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
