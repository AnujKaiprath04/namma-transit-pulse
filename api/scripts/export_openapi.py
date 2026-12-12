"""Write the API's OpenAPI schema to api/openapi.json (the web app generates its types from it).

Why a committed file: the Next.js build and CI can generate TypeScript types without starting
the API, and a test fails when the schema changes without regenerating it.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from app.config import load_settings
from app.main import create_app

OUT = Path(__file__).resolve().parents[1] / "openapi.json"


def schema_text() -> str:
    return json.dumps(create_app(load_settings()).openapi(), indent=2, ensure_ascii=False) + "\n"


def main() -> int:
    OUT.write_text(schema_text(), encoding="utf-8")
    print(f"wrote {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
