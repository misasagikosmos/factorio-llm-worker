"""Render an audit map PNG of the mine area from live game state via RCON.

Usage: cd factorio-llm-worker && uv run --with pillow python tools/render_audit.py [out.png]

Draws drills / belts / underground belts (pair validity) / poles / roboports
(with construction-radius coverage circles) / ghosts (name-coded, red ring =
uncovered by any roboport). Prints stats on stdout. Remote-audit channel.
"""
import math
import os
import sys
from pathlib import Path

from factorio_llm_worker.config import RconConfig
from factorio_llm_worker.rcon import RconClient

AREA = (462, -163, 598, -22)
SCALE = 7
COVER_RADIUS = 45.0
COLORS = {
    "bg": (24, 26, 30), "grid": (38, 40, 46),
    "drill": (232, 195, 74), "belt": (74, 163, 232),
    "ug_ok": (80, 220, 120), "ug_bad": (240, 80, 80),
    "pole": (200, 200, 200), "roboport": (255, 140, 60),
    "cover": (255, 140, 60),
    "ghost_belt": (150, 160, 170), "ghost_drill": (200, 170, 60),
    "ghost_pole": (160, 160, 160), "ghost_ug": (220, 120, 220),
    "ghost_robo": (200, 120, 60), "uncovered": (255, 60, 60),
}
GHOST_COLOR = {
    "express-transport-belt": "ghost_belt",
    "electric-mining-drill": "ghost_drill",
    "medium-electric-pole": "ghost_pole",
    "express-underground-belt": "ghost_ug",
    "roboport": "ghost_robo",
}

LUA = """
do
  local s = game.surfaces['nauvis']
  local names = {'electric-mining-drill','express-transport-belt','express-underground-belt','medium-electric-pole','roboport','entity-ghost'}
  local all = s.find_entities_filtered({area={left_top={x=%d,y=%d},right_bottom={x=%d,y=%d}}, name=names})
  for _, e in ipairs(all) do
    local parts = {e.name, string.format('%%.1f', e.position.x), string.format('%%.1f', e.position.y), tostring(e.direction or -1)}
    if e.name == 'express-underground-belt' then
      local ok, t = pcall(function() return e.belt_to_ground_type end)
      parts[#parts+1] = ok and t or '-'
      local ok2, n = pcall(function() return e.underground_belt_neighbour end)
      if ok2 and n then
        parts[#parts+1] = string.format('%%.1f,%%.1f', n.position.x, n.position.y)
      else
        parts[#parts+1] = '-'
      end
    end
    if e.name == 'entity-ghost' then
      local ok, g = pcall(function() return e.ghost_name end)
      parts[#parts+1] = ok and g or '?'
    end
    rcon.print(table.concat(parts, '|'))
  end
end
""" % AREA


def _run_lua(script: str) -> str:
    """Run a lua snippet through rcon_lua.py (proven pattern; inline
    RconClient lua kept hitting pitfall N/E on long commands)."""
    import subprocess
    import tempfile
    from factorio_llm_worker.config import RconConfig
    cfg = RconConfig.from_env()
    with tempfile.NamedTemporaryFile("w", suffix=".lua", delete=False) as f:
        f.write(script)
        path = f.name
    proc = subprocess.run(
        [sys.executable, "/Users/kosmos/factorio/tools/rcon_lua.py", path],
        capture_output=True, text=True,
        env={**os.environ, "FACTORIO_RCON_PASSWORD": cfg.password}, cwd=os.getcwd())
    Path(path).unlink(missing_ok=True)
    if proc.returncode != 0:
        raise RuntimeError(f"rcon_lua failed: {proc.stderr[:200]}")
    return proc.stdout


_AREA_LUA = ("local s = game.surfaces['nauvis'] "
            "local a = s.find_entities_filtered({area={left_top={x=%d,y=%d},right_bottom={x=%d,y=%d}}, name={%s}}) "
            "local t = {}")


def fetch_entities():
    ax0, ay0, ax1, ay1 = AREA
    groups = {
        "express-transport-belt": "t[#t+1] = string.format('%.1f,%.1f,%.0f', e.position.x, e.position.y, e.direction or -1)",
        "electric-mining-drill": "t[#t+1] = string.format('%.1f,%.1f,%.0f', e.position.x, e.position.y, e.direction or -1)",
        "medium-electric-pole": "t[#t+1] = string.format('%.1f,%.1f,%.0f', e.position.x, e.position.y, e.direction or -1)",
        "roboport": "t[#t+1] = string.format('%.1f,%.1f,%.0f', e.position.x, e.position.y, e.direction or -1)",
        "express-underground-belt": (
            "local ok, ty = pcall(function() return e.belt_to_ground_type end) "
            "local ok2, n = pcall(function() return e.underground_belt_neighbour end) "
            "t[#t+1] = string.format('%.1f,%.1f,%.0f,%s,%s', e.position.x, e.position.y, e.direction or -1, "
            "ok and ty or '-', (ok2 and n) and string.format('%.1f,%.1f', n.position.x, n.position.y) or '-')"),
        "entity-ghost": (
            "local ok, g = pcall(function() return e.ghost_name end) "
            "t[#t+1] = string.format('%.1f,%.1f,%.0f,%s', e.position.x, e.position.y, e.direction or -1, ok and g or '?')"),
    }
    ents = []
    for name, body in groups.items():
        script = "do " + (_AREA_LUA % (ax0, ay0, ax1, ay1, "'" + name + "'")) +                  " for _, e in ipairs(a) do " + body + " end rcon.print(table.concat(t, ';')) end"
        out = _run_lua(script)
        for line in out.strip().splitlines():
            line = line.strip()
            if not line or line.startswith("error"):
                continue
            for row in line.split(";"):
                p = row.split(",")
                if len(p) < 3:
                    continue
                e = {"name": name, "x": float(p[0]), "y": float(p[1]), "dir": int(float(p[2]))}
                if name == "express-underground-belt" and len(p) >= 6:
                    e["b2g"] = p[3]
                    e["nb"] = None if p[4] == "-" else (float(p[4]), float(p[5]))
                if name == "entity-ghost" and len(p) >= 4:
                    e["ghost"] = p[3]
                ents.append(e)
    return ents


def main():
    from PIL import Image, ImageDraw
    out_path = Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/audit_map.png")
    ents = fetch_entities()
    x0, y0, x1, y1 = AREA
    w, h = int((x1 - x0) * SCALE), int((y1 - y0) * SCALE)
    img = Image.new("RGB", (w, h), COLORS["bg"])
    dr = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d2 = ImageDraw.Draw(dr)

    def px(x, y):
        return ((x - x0) * SCALE, (y - y0) * SCALE)

    for gx in range(x0, x1 + 1, 10):
        d2.line([px(gx, y0), px(gx, y1)], fill=COLORS["grid"] + (120,), width=1)
    for gy in range(y0, y1 + 1, 10):
        d2.line([px(x0, gy), px(x1, gy)], fill=COLORS["grid"] + (120,), width=1)

    roboports = [e for e in ents if e["name"] == "roboport"]
    for rp in roboports:
        cx, cy = px(rp["x"], rp["y"])
        r = COVER_RADIUS * SCALE
        d2.ellipse([cx - r, cy - r, cx + r, cy + r], outline=COLORS["cover"] + (110,), width=2)
        d2.ellipse([cx - r, cy - r, cx + r, cy + r], fill=COLORS["cover"] + (14,))

    def covered(x, y):
        return any(math.hypot(x - rp["x"], y - rp["y"]) <= COVER_RADIUS for rp in roboports)

    stats = {"drill": 0, "belt": 0, "ug": 0, "ug_ok": 0, "ug_bad": 0, "pole": 0,
             "roboport": 0, "ghost": 0, "ghost_uncovered": 0}
    ug_ends = {(e["x"], e["y"]): e for e in ents if e["name"] == "express-underground-belt"}

    for e in ents:
        n = e["name"]
        cx, cy = px(e["x"], e["y"])
        if n == "entity-ghost":
            stats["ghost"] += 1
            key = GHOST_COLOR.get(e.get("ghost", ""), "ghost_belt")
            s = SCALE - 2
            d2.rectangle([cx - s / 2, cy - s / 2, cx + s / 2, cy + s / 2],
                         outline=COLORS[key] + (255,), width=2)
            if not covered(e["x"], e["y"]):
                stats["ghost_uncovered"] += 1
                s2 = SCALE + 2
                d2.rectangle([cx - s2 / 2, cy - s2 / 2, cx + s2 / 2, cy + s2 / 2],
                             outline=COLORS["uncovered"] + (255,), width=2)
            continue
        if n == "electric-mining-drill":
            stats["drill"] += 1
            s = SCALE * 3
            d2.rectangle([cx - s / 2, cy - s / 2, cx + s / 2, cy + s / 2], fill=COLORS["drill"])
            continue
        if n == "express-transport-belt":
            stats["belt"] += 1
            t = 3
            if e["dir"] in (0, 8):
                d2.rectangle([cx - t / 2, cy - SCALE / 2, cx + t / 2, cy + SCALE / 2], fill=COLORS["belt"])
            else:
                d2.rectangle([cx - SCALE / 2, cy - t / 2, cx + SCALE / 2, cy + t / 2], fill=COLORS["belt"])
            continue
        if n == "medium-electric-pole":
            stats["pole"] += 1
            d2.ellipse([cx - 2, cy - 2, cx + 2, cy + 2], fill=COLORS["pole"])
            continue
        if n == "roboport":
            stats["roboport"] += 1
            s = SCALE * 2
            d2.rectangle([cx - s / 2, cy - s / 2, cx + s / 2, cy + s / 2], fill=COLORS["roboport"])
            continue
        if n == "express-underground-belt":
            stats["ug"] += 1
            nb = e.get("nb")
            ok = nb is not None and (nb[0], nb[1]) in ug_ends and                 ug_ends[(nb[0], nb[1])].get("b2g") != e.get("b2g")
            if ok:
                stats["ug_ok"] += 1
                nx, ny = px(nb[0], nb[1])
                d2.line([cx, cy, nx, ny], fill=COLORS["ug_ok"] + (255,), width=2)
            else:
                stats["ug_bad"] += 1
            s = SCALE - 1
            d2.rectangle([cx - s / 2, cy - s / 2, cx + s / 2, cy + s / 2],
                         outline=COLORS["ug_ok" if ok else "ug_bad"] + (255,), width=2)
            continue

    img.paste(dr, (0, 0), dr)
    img.save(out_path)
    print(stats)
    print("saved", out_path, img.size)


if __name__ == "__main__":
    main()

