"""factorio-llm-worker command line.

  factorio-llm-worker [serve]      run the MCP server on stdio (default)
  factorio-llm-worker doctor       check RCON + mod without doing anything else
  factorio-llm-worker package-mod  zip the mod as factorio-llm-worker_<version>.zip

Connection settings come from environment variables (see config.py):
  FACTORIO_RCON_HOST, FACTORIO_RCON_PORT, FACTORIO_RCON_PASSWORD
"""

from __future__ import annotations

import asyncio
import json
import sys
import zipfile
from pathlib import Path

from .bridge import ModError
from .config import make_bridge
from .rcon import RconError
from .tools.common import check_protocol_data

ROOT = Path(__file__).resolve().parents[2]
MOD_DIR = ROOT / "mod" / "factorio-llm-worker"


async def _doctor() -> int:
    bridge = make_bridge()
    try:
        data = await bridge.call("ping")
    except (RconError, ModError) as e:
        print(f"doctor: FAILED - {e}", file=sys.stderr)
        return 1
    finally:
        bridge.rcon.close()
    try:
        check_protocol_data(data)
    except Exception as e:  # ToolError from the gate
        print(f"doctor: FAILED - {e}", file=sys.stderr)
        return 1
    print(f"doctor: OK - mod {data.get('mod_version')}, "
          f"Factorio {data.get('factorio_version')}, tick {data.get('tick')}")
    return 0


def package_mod(out: Path) -> Path:
    info = json.loads((MOD_DIR / "info.json").read_text())
    folder = f"{info['name']}_{info['version']}"
    out.mkdir(parents=True, exist_ok=True)
    target = out / f"{folder}.zip"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(MOD_DIR.rglob("*")):
            if f.is_file():
                z.write(f, f"{folder}/{f.relative_to(MOD_DIR)}")
    return target


def main(argv: list[str] | None = None) -> None:
    args = list(sys.argv[1:] if argv is None else argv)
    cmd = args[0] if args else "serve"
    if cmd == "serve":
        from .server import run
        run()
    elif cmd == "doctor":
        sys.exit(asyncio.run(_doctor()))
    elif cmd == "package-mod":
        out = Path(args[1]) if len(args) > 1 else ROOT / "dist"
        print(package_mod(out))
    else:
        print(f"unknown command: {cmd}", file=sys.stderr)
        sys.exit(2)

