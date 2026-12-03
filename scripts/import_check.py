"""Print the routes the ASGI app actually registers (build sanity check)."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main() -> int:
    from app.main import app

    print(f"routes: {len(app.routes)}")
    for route in app.routes:
        methods = sorted(getattr(route, "methods", []) or [])
        print(f"  {','.join(methods) or 'MOUNT':<12} {route.path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
