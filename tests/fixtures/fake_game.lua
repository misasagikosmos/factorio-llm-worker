game = { tick = 123 }
local function mk_entity(name, x, y, extra)
  local e = { name = name, position = { x = x, y = y } }
  for k, v in pairs(extra or {}) do e[k] = v end
  return e
end
local entities = {
  mk_entity("iron-ore", 10, 10, { amount = 1000, force = "player" }),
  mk_entity("iron-ore", 11, 10, { amount = 500, force = "player" }),
  mk_entity("tree", 12, 12, { force = "player" }),
  mk_entity("straight-rail", 20, 20, { direction = 0, electric_network_id = 1, force = "player" }),
  mk_entity("substation", 30, 30, { electric_network_id = 1, force = "player" }),
  mk_entity("roboport", 40, 40, { energy = 50, electric_network_id = 1, force = "player" }),
  mk_entity("electric-mining-drill", 15, 15, { direction = 0, electric_network_id = 1, status = 1, force = "player" }),
  mk_entity("express-transport-belt", 16, 15, { direction = 0, force = "player" }),
  mk_entity("medium-electric-pole", 17, 17, { electric_network_id = 1, force = "player" }),
  mk_entity("entity-ghost", 18, 18, { direction = 0, ghost_name = "electric-mining-drill", force = "player" }),
  mk_entity("roboport", 41, 41, { energy = 0, electric_network_id = 1, force = "player" }),
}
local fake_net = { network_id = 7, get_item_count = function(item) if item == "iron-plate" then return 42 end return 0 end }
local surface = { name = "nauvis" }
function surface.find_entities_filtered(filter) return entities end
function surface.find_tiles_filtered(filter)
  return { { name = "grass" }, { name = "water" }, { name = "cliff" } }
end
function surface.find_logistic_network_by_position(pos, force) return fake_net end
game.surfaces = { nauvis = surface }
local player_force = { logistic_networks = { nauvis = { fake_net } } }
function player_force.is_chunk_charted(surface, chunk)
  if chunk.x == 99 and chunk.y == 99 then return false end
  return true
end
game.forces = { player = player_force }
prototypes = { entity = {
  ["electric-mining-drill"] = { name = "electric-mining-drill", type = "mining-drill", energy_usage = 0.09, mining_speed = 1,
    selection_box = { left_top = { x = -1.5, y = -1.5 }, right_bottom = { x = 1.5, y = 1.5 } },
    collision_box = { left_top = { x = -1.34, y = -1.34 }, right_bottom = { x = 1.34, y = 1.34 } } },
  ["roboport"] = { name = "roboport", type = "roboport", construction_radius = 55, logistic_radius = 55,
    selection_box = { left_top = { x = -2, y = -2 }, right_bottom = { x = 2, y = 2 } } },
  ["express-transport-belt"] = { name = "express-transport-belt", type = "transport-belt", max_distance = 9 },
} }
perception = dofile(MOD_PATH .. "/scripts/handlers/perception.lua")

