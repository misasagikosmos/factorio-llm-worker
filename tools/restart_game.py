"""Restart Factorio as a headless multiplayer server, safely.

Flow:  1. RCON /save to a backup zip  2. SIGTERM the running game
       3. launch `factorio --start-server <backup>` detached
       4. poll the mod's ping until the version gates pass.

Requires FACTORIO_RCON_PASSWORD. FACTORIO_BIN / FACTORIO_SAVE_DIR override
the Steam install path and the saves directory.
"""

from __future__ import annotations

import asyncio
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

from factorio_llm_worker.config import RconConfig
from factorio_llm_worker.rcon import RconClient, RconError

DEFAULT_BIN = (
    Path.home()
    / "Library/Application Support/Steam/steamapps/common/Factorio/factorio.app/Contents/MacOS/factorio"
)
DEFAULT_SAVE_DIR = Path.home() / "Library/Application Support/factorio/saves"
BACKUP_NAME = "worker-restart-latest"


def find_pids() -> list[int]:
    out = subprocess.run(["pgrep", "-x", "factorio"], capture_output=True, text=True)
    return [int(x) for x in out.stdout.split() if x.isdigit()]


async def save_backup(config: RconConfig, name: str = BACKUP_NAME) -> str:
    client = RconClient(host=config.host, port=config.port, password=config.password)
    try:
        reply = await client.exec(f"/save {name}")
    finally:
        client.close()
    if "Saving map" not in reply:
        raise RuntimeError(f"/save did not confirm: {reply!r}")
    return reply


def terminate(pids: list[int], timeout_s: float = 30.0) -> None:
    for pid in pids:
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if not any(_alive(pid) for pid in pids):
            return
        time.sleep(1)
    raise RuntimeError(f"factorio processes still alive after {timeout_s}s: {pids}")


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False


def launch_server(binary: Path, save: Path, log: Path, config: RconConfig) -> subprocess.Popen:
    handle = log.open("ab")
    return subprocess.Popen(
        [str(binary), "--start-server", str(save),
         "--rcon-bind", f"{config.host}:{config.port}",
         "--rcon-password", config.password],
        stdin=subprocess.DEVNULL, stdout=handle, stderr=subprocess.STDOUT,
        start_new_session=True, cwd=str(binary.parent),
    )


async def wait_for_doctor(config: RconConfig, timeout_s: float = 180.0) -> dict:
    from factorio_llm_worker.bridge import Bridge
    from factorio_llm_worker.tools.common import check_protocol_data
    deadline = time.monotonic() + timeout_s
    last_error = "no attempt"
    while time.monotonic() < deadline:
        client = RconClient(host=config.host, port=config.port, password=config.password)
        try:
            data = await Bridge(client).call("ping")
            check_protocol_data(data)
            return data
        except Exception as e:  # RconError, ModError, ToolError - retry until deadline
            last_error = str(e)
        finally:
            client.close()
        time.sleep(2)
    raise RuntimeError(f"doctor never passed after {timeout_s}s: {last_error}")


async def restart() -> int:
    config = RconConfig.from_env()
    if not config.password:
        print("restart: FACTORIO_RCON_PASSWORD is required", file=sys.stderr)
        return 2
    binary = Path(os.environ.get("FACTORIO_BIN", str(DEFAULT_BIN)))
    save_dir = Path(os.environ.get("FACTORIO_SAVE_DIR", str(DEFAULT_SAVE_DIR)))
    if not binary.is_file():
        print(f"restart: factorio binary not found: {binary}", file=sys.stderr)
        return 2
    backup = save_dir / f"{BACKUP_NAME}.zip"
    pids = find_pids()
    if pids:
        print("restart: saving backup via RCON...", flush=True)
        await save_backup(config)
        print(f"restart: terminating {pids}...", flush=True)
        terminate(pids)
    else:
        print(f"restart: no running game; using existing backup {backup}", flush=True)
        if not backup.is_file():
            print(f"restart: backup not found: {backup}", file=sys.stderr)
            return 2
    print(f"restart: launching headless server on {backup}...", flush=True)
    launch_server(binary, backup, save_dir.parent / "factorio-server-restart.log", config)
    data = await wait_for_doctor(config)
    print(f"restart: OK - mod {data.get('mod_version')}, Factorio {data.get('factorio_version')}, tick {data.get('tick')}", flush=True)
    return 0


def main() -> None:
    sys.exit(asyncio.run(restart()))


if __name__ == "__main__":
    main()

