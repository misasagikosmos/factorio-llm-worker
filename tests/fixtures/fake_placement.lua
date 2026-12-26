game = { tick = 999, forces = { player = {} } }
created = {}
local existing = {
  -- Real Factorio reports the ghost at requested + 0.5 (pitfall P).
  { name = "entity-ghost", ghost_name = "electric-mining-drill", position = { x = 10.5, y = 10.5 }, valid = true },
  { name = "entity-ghost", ghost_name = "express-transport-belt", position = { x = 20.5, y = 20.5 }, direction = 4, valid = true },
  { name = "entity-ghost", ghost_name = "big-electric-pole", position = { x = 999.5, y = 5.5 }, valid = true },
  -- Built 3x3 roboport reports a CENTER position (544,-89); Factorio 2.x
  -- selection_box is absolute {left_top, right_bottom}. A plan item at
  -- (543.5,-89.5) sits inside its footprint and must count as exists.
  { name = "roboport", position = { x = 544, y = -89 }, direction = 0, valid = true,
    selection_box = { left_top = { x = 543, y = -90 }, right_bottom = { x = 545, y = -88 } } },
  -- Built UGB pair (bots finished them between runs, 2026-12-26): a plan
  -- replaying the same pair must report exists/exists, NOT pair rollback.
  { name = "express-underground-belt", position = { x = 40.5, y = 40.5 }, direction = 0, valid = true,
    belt_to_ground_type = "input", underground_belt_neighbour = { position = { x = 40.5, y = 38.5 } } },
  { name = "express-underground-belt", position = { x = 40.5, y = 38.5 }, direction = 0, valid = true,
    belt_to_ground_type = "output", underground_belt_neighbour = { position = { x = 40.5, y = 40.5 } } },
}
local surface = { name = "nauvis" }
-- Emulate real occupancy: can_place is false where an existing entity's
-- footprint already sits (roboport center 544,-89 covers 543..545 x -90..-88).
function surface.can_place_entity(spec)
  if spec.position.x == 999 then return false end
  local fx = math.floor(spec.position.x + 0.001)
  local fy = math.floor(spec.position.y + 0.001)
  if fx >= 543 and fx <= 545 and fy >= -90 and fy <= -88 then return false end
  return true
end
function surface.create_entity(spec)
  created[#created + 1] = spec
  local ghost = { name = "entity-ghost", ghost_name = spec.inner_name, position = { x = spec.position.x + 0.5, y = spec.position.y + 0.5 }, direction = spec.direction, valid = true }
  if spec.type then ghost.belt_to_ground_type = spec.type end
  -- Pair readback needs the created ghost to be findable afterwards:
  -- track it like a real surface would.
  existing[#existing + 1] = ghost
  return ghost
end
function surface.find_entities_filtered(filter) return existing end
game.surfaces = { nauvis = surface }
placement = dofile(MOD_PATH .. "/scripts/handlers/placement.lua")

