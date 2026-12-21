"""Generate disposable example layers, then run the public entry point."""
from pathlib import Path
import json
import subprocess
import sys
import tempfile


def main() -> int:
    with tempfile.TemporaryDirectory() as work:
        paths = []
        layers = {
            "defaults.json": {"network": {"timeout": 30, "retries": 2}, "features": ["baseline"]},
            "development.json": {"network": {"timeout": "45s"}, "features": ["debug", "trace"]},
            "workstation.json": {"network": {"retries": 4}},
        }
        for name, value in layers.items():
            path = Path(work) / name
            path.write_text(json.dumps(value), encoding="utf-8")
            paths.append(str(path))
        cli = [sys.executable, str(Path(__file__).with_name("config_origin.py"))]
        for key in ("network.timeout", "/network", "/features/1"):
            subprocess.run([*cli, "--key", key, *paths], check=True)
            print(flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
