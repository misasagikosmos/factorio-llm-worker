"""Scoped-diff rebuild workflow (codex review patch-plan step 3).

wipe-then-apply is unsafe as a routine retry: it leaves ghosts behind, can
remove unrelated infrastructure, and can follow with a partial apply of a
plan that already contains gaps. This script instead:

  1. snapshots the site (inspect_build),
  2. computes an EXACT removal manifest: old-plan items the new plan does
     not reproduce verbatim (name+tile+direction+type),
  3. removes only that manifest (remove_items, dry-run preview first),
  4. re-scans, previews the new plan against the projected site,
  5. applies with pair-grouped rollback (placement.lua),
  6. reads back and /saves.

Aborts before apply on any blocked/failed preview item; takes a pre-removal
checkpoint save; refuses the final /save when removal reported failures or
apply reported failures (round-2 advisor P0: a partial cutover must never
be saved).

Usage:
  FACTORIO_RCON_PASSWORD=... uv run python tools/scoped_rebuild.py \
      --old-plan old.json --new-plan new.json --apply
Plan JSON: {"candidate": ..., "joint": ..., "items": [...]}
"""
import argparse
import asyncio
import json
from pathlib import Path

from factorio_llm_worker.config import RconConfig, make_bridge
from factorio_llm_worker.rcon import RconClient

DEFAULT_AREA = {"left_top": {"x": 460, "y": -165}, "right_bottom": {"x": 600, "y": -20}}


def _key(it: dict) -> tuple:
    return (it["name"], round(it["position"]["x"], 1), round(it["position"]["y"], 1),
            it.get("direction"), it.get("type"))


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--old-plan", required=True)
    ap.add_argument("--new-plan", required=True)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--save-name", default="scoped-rebuild")
    args = ap.parse_args()

    old_items = json.loads(Path(args.old_plan).read_text())["items"]
    new_items = json.loads(Path(args.new_plan).read_text())["items"]
    new_keys = {_key(it) for it in new_items}
    manifest = [it for it in old_items if _key(it) not in new_keys]
    print(f"old items {len(old_items)}, new items {len(new_items)}, removal manifest {len(manifest)}")
    if not new_items:
        print("ABORT: new plan is empty; refusing destructive cutover")
        return

    bridge = make_bridge()
    print("ping:", (await bridge.call("ping"))["tick"])
    # Round-2 advisor P0: checkpoint BEFORE any removal so a failed cutover
    # can be recovered.
    cfg = RconConfig.from_env()
    ck = RconClient(host=cfg.host, port=cfg.port, password=cfg.password)
    ck_name = f"{args.save_name}-pre-cutover"
    print("checkpoint:", (await ck.exec(f"/save {ck_name}")).strip()[:60])
    ck.close()
    dry = await bridge.call("remove_items", {"surface": "nauvis", "items": manifest, "dry_run": True})
    print("removal preview:", {k: dry[k] for k in ("removed", "skipped") if k in dry})
    if not args.apply:
        print("dry-run only; pass --apply to execute")
        return
    cutover_ok = True
    if manifest:
        real = await bridge.call("remove_items", {"surface": "nauvis", "items": manifest, "dry_run": False})
        print("removed:", {k: real[k] for k in ("removed", "skipped", "failed") if k in real})
        if real.get("failed"):
            print(f"ABORT: removal reported {real['failed']} failures; site left as-is (checkpoint: {ck_name})")
            return
    else:
        print("removal manifest empty; nothing to remove (no-op)")
    obs = await bridge.call("inspect_build", {"surface": "nauvis", "area": DEFAULT_AREA, "limit": 4000})
    print("post-removal counts:", obs.get("counts"))
    prev = await bridge.call("build_plan_ghosts", {"surface": "nauvis", "items": new_items, "dry_run": True})
    print("preview:", prev.get("summary"))
    summ = prev.get("summary") or {}
    if summ.get("blocked") or summ.get("failed"):
        print(f"ABORT: preview blocked/failed; site left as-is after removal (checkpoint: {ck_name})")
        return
    apply_res = await bridge.call("build_plan_ghosts", {"surface": "nauvis", "items": new_items, "dry_run": False})
    print("apply:", apply_res.get("summary"))
    for r in apply_res.get("results") or []:
        if r.get("status") == "failed":
            print("FAILED:", r.get("item"), r.get("error"))
            cutover_ok = False
    if not cutover_ok:
        print(f"ABORT: apply reported failures; NOT saving (checkpoint: {ck_name})")
        return
    obs2 = await bridge.call("inspect_build", {"surface": "nauvis", "area": DEFAULT_AREA, "limit": 4000})
    print("post-apply counts:", obs2.get("counts"))
    c = RconClient(host=cfg.host, port=cfg.port, password=cfg.password)
    print("save:", (await c.exec(f"/save {args.save_name}")).strip()[:60])
    c.close()


if __name__ == "__main__":
    asyncio.run(main())

