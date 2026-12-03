"""Capture evidence screenshots with a real Chromium (Playwright).

Usage:
    python scripts/capture_evidence.py --base-url <service-url> --outdir docs/evidence

The report page is opened from the local file system; --base-url is optional and
only used for the live /docs screenshot.
"""

from __future__ import annotations

import argparse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default=None)
    parser.add_argument("--outdir", default=str(ROOT / "docs" / "evidence"))
    parser.add_argument("--report", default=str(ROOT / "docs" / "evidence" / "report.html"))
    args = parser.parse_args()

    from playwright.sync_api import sync_playwright

    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    report_uri = Path(args.report).resolve().as_uri()
    shots: list[tuple[str, str]] = []

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 1400, "height": 1000})
        page.goto(report_uri, wait_until="load")

        for anchor, filename in (
            ("#ac-matrix", "shot-01-ac-matrix.png"),
            ("#openapi", "shot-02-endpoints.png"),
            ("#test-summary", "shot-03-pytest.png"),
            ("#db-schema", "shot-04-schema.png"),
        ):
            target = page.locator(anchor)
            target.scroll_into_view_if_needed()
            path = outdir / filename
            target.locator("xpath=following-sibling::*[1]").screenshot(path=str(path))
            shots.append((filename, str(path)))

        if args.base_url:
            docs_page = browser.new_page(viewport={"width": 1400, "height": 1000})
            docs_page.goto(args.base_url.rstrip("/") + "/docs", wait_until="networkidle")
            try:
                docs_page.wait_for_selector(".opblock", timeout=15000)
            except Exception:
                print("swagger-ui did not render; skipping live /docs screenshot")
            else:
                path = outdir / "shot-05-live-docs.png"
                docs_page.screenshot(path=str(path), full_page=True)
                shots.append(("shot-05-live-docs.png", str(path)))

        browser.close()

    for filename, path in shots:
        size = Path(path).stat().st_size
        print(f"{filename} {size} bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
