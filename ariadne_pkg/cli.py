"""CLI entrypoint for the standalone Ariadne Python package."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path


def _load_runtime():
    here = Path(__file__).resolve().parent
    bundled = here / "ariadne.py"
    source = here.parent / "plugin" / "runtime" / "ariadne.py"
    target = bundled if bundled.is_file() else source
    if not target.is_file():
        raise SystemExit(f"ariadne: runtime not found at {target}")
    spec = importlib.util.spec_from_file_location("ariadne_runtime", target)
    if spec is None or spec.loader is None:
        raise SystemExit(f"ariadne: could not load runtime from {target}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def main(argv: list[str] | None = None) -> int:
    runtime = _load_runtime()
    return runtime.main(argv)


if __name__ == "__main__":
    raise SystemExit(main())
