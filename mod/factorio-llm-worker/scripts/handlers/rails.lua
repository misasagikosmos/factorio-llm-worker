-- Rail handler: rail_extend_greedy (endpoint greedy, ghost-only).
-- Greedy geometry comes from the game itself: LuaRailEnd.get_rail_extensions("rail")
-- (pitfall X). Ghosts do not expose get_rail_end ("Entity is not rail", probed
-- 2026-12-24), so one apply call places ONE ghost; call again after robots build
-- it to continue the chain. Verification is endpoint readback, never can_place
-- (can_place is always true on rails).
local common = require("scripts.common")

local M = {}

local function is_rail_name(name)
  return type(name) == "string" and name:find("rail", 1, true) ~= nil
    and name:find("signal", 1, true) == nil and name ~= "entity-ghost"
end

local function find_rail(surface, position, radius)
  local ok, found = common.safe(function()
    return surface.find_entities_filtered({ position = position, radius = radius or 1.5 })
  end)
  if not ok then return nil end
  for _, e in ipairs(found or {}) do
    if is_rail_name(e.name) and e.position
      and math.floor(e.position.x) == math.floor(position.x)
      and math.floor(e.position.y) == math.floor(position.y) then
      return e
    end
  end
  return nil
end

local function end_candidates(entity, index)
  local ok, re = common.safe(function() return entity.get_rail_end(index) end)
  if not ok or not re then return nil, ok and "get_rail_end returned nil" or re end
  local ok2, ext = common.safe(function() return re.get_rail_extensions("rail") end)
  if not ok2 then return nil, ext end
  local out = {}
  for _, x in ipairs(ext or {}) do
    out[#out + 1] = { name = x.name, position = { x = x.position.x, y = x.position.y }, direction = x.direction }
  end
  return out, re
end

local function end_location(re)
  local ok, loc = common.safe(function() return re.location end)
  if not ok or not loc then return nil end
  return { position = { x = loc.position.x, y = loc.position.y }, direction = loc.direction }
end

local function occupied(surface, candidate)
  local ok, found = common.safe(function()
    return surface.find_entities_filtered({ position = candidate.position, radius = 0.5 })
  end)
  if not ok then return false end
  return #found > 0
end

local function pick_end(surface, entity, end_index)
  if type(end_index) == "number" then
    local candidates, re = end_candidates(entity, end_index)
    if not candidates then error("no rail end " .. end_index .. ": " .. tostring(re)) end
    return end_index, candidates, re
  end
  -- Free end heuristic: the end whose straight-rail extension is unoccupied.
  for idx = 0, 1 do
    local candidates, re = end_candidates(entity, idx)
    if candidates then
      for _, c in ipairs(candidates) do
        if c.name == "straight-rail" and not occupied(surface, c) then
          return idx, candidates, re
        end
      end
    end
  end
  -- Fallback: end 0.
  local candidates, re = end_candidates(entity, 0)
  if not candidates then error("no rail ends available") end
  return 0, candidates, re
end

function M.rail_extend_greedy(params)
  local surface, err = common.resolve_surface(params and params.surface)
  if not surface then error(err) end
  if type(params) ~= "table" or type(params.from) ~= "table" or type(params.from.position) ~= "table" then
    error("from.position is required")
  end
  local entity = find_rail(surface, params.from.position)
  if not entity then error("no rail entity at from.position") end
  local idx, candidates, re = pick_end(surface, entity, params.end_index)
  local result = {
    dry_run = params.dry_run ~= false,
    from = { name = entity.name, position = { x = entity.position.x, y = entity.position.y } },
    end_index = idx,
    end_location = end_location(re),
    candidates = candidates,
  }
  if result.dry_run then
    result.status = "preview"
    return result
  end
  local chosen = nil
  if type(params.choose) == "number" and candidates[params.choose] then
    chosen = candidates[params.choose]
  else
    for _, c in ipairs(candidates) do
      if not occupied(surface, c) then chosen = c; break end
    end
  end
  if not chosen then
    result.status = "blocked"
    result.error = "all extensions occupied"
    return result
  end
  result.chosen = chosen
  local ok, res = common.safe(function()
    return surface.can_place_entity({ name = chosen.name, position = chosen.position, direction = chosen.direction, force = entity.force })
  end)
  if not ok or res ~= true then
    result.status = "blocked"
    result.error = "can_place failed: " .. tostring(res)
    return result
  end
  local ok2, ghost = common.safe(function()
    return surface.create_entity({ name = "entity-ghost", inner_name = chosen.name, position = chosen.position, direction = chosen.direction, force = entity.force })
  end)
  if not ok2 or not ghost or not ghost.valid then
    result.status = "failed"
    result.error = ok2 and "create_entity returned no valid ghost" or tostring(ghost)
    return result
  end
  result.status = "placed"
  result.placed_position = { x = ghost.position.x, y = ghost.position.y }
  if type(ghost.direction) == "number" then result.placed_direction = ghost.direction end
  result.verified = math.floor(ghost.position.x) == math.floor(chosen.position.x)
    and math.floor(ghost.position.y) == math.floor(chosen.position.y)
    and ghost.direction == chosen.direction
  result.next_action = "wait for robot build, then call again from placed_position (ghost has no rail ends)"
  return result
end

function M.register(dispatch)
  dispatch.register("rail_extend_greedy", M.rail_extend_greedy)
end

return M
