game = { tick = 999, forces = { player = {} } }
destroyed = {}
local function mk(name, x, y, extra)
  local e = { name = name, position = { x = x, y = y }, valid = true }
  if extra then for k, v in pairs(extra) do e[k] = v end end
  -- closure over e (no self param): lupa Lua does not pass a receiver on
  -- dot-calls; Factorio's real entity.destroy() works dot-style.
  e.destroy = function()
    destroyed[#destroyed + 1] = e
    e.valid = false
    e.destroyed = true
    return true
  end
  return e
end
existing = {
  mk("entity-ghost", 470.5, -149.5, { ghost_name = "express-underground-belt" }),
  mk("express-underground-belt", 472.5, -149.5, { belt_to_ground_type = "output" }),
  mk("express-transport-belt", 474.5, -149.5),
  mk("entity-ghost", 476.5, -149.5, { ghost_name = "express-underground-belt" }),
}
local surface = { name = "nauvis" }
function surface.find_entities_filtered(f)
  local out = {}
  if f.position then
    for _, e in ipairs(existing) do
      if math.floor(e.position.x) == math.floor(f.position.x)
        and math.floor(e.position.y) == math.floor(f.position.y) then
        out[#out + 1] = e
      end
    end
    return out
  end
  if f.area then
    local lt, rb = f.area.left_top, f.area.right_bottom
    for _, e in ipairs(existing) do
      local inarea = e.position.x >= lt.x and e.position.x <= rb.x
        and e.position.y >= lt.y and e.position.y <= rb.y
      -- emulate real find_entities_filtered: name matches OUTER name only
      local named = false
      for _, n in ipairs(f.name or {}) do
        if e.name == n then named = true end
      end
      if inarea and named then out[#out + 1] = e end
    end
    return out
  end
  return out
end
function surface.can_place_entity(spec) return true end
game.surfaces = { nauvis = surface }
deconstruct = dofile(MOD_PATH .. "/scripts/handlers/deconstruct.lua")
