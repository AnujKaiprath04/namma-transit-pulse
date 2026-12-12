"""The committed OpenAPI schema (source of the web app's TypeScript types) is up to date."""

from __future__ import annotations

import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "export_openapi.py"


def test_openapi_json_is_current() -> None:
    spec = importlib.util.spec_from_file_location("export_openapi", SCRIPT)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    committed = mod.OUT.read_text(encoding="utf-8")
    assert committed == mod.schema_text(), "run `make api-types` and commit the result"
