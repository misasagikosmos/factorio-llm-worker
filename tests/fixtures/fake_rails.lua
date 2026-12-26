
game = { tick = 999, forces = { player = {} } }
created = {}
local function make_end(loc, ext)
  return { location = loc, get_rail_extensions = function(self, item) return ext end }
end
local stub = { name = "straight-rail", position = { x = 453, y = 75 }, direction = 0, force = game.forces.player }
function stub.get_rail_end(idx)
  if idx == 0 then
    return make_end({ position = { x = 453, y = 74 }, direction = 0 }, {
      { name = "straight-rail", position = { x = 453, y = 73 }, direction = 0 },
      { name = "curved-rail-a", position = { x = 453, y = 72 }, direction = 0 },
      { name = "curved-rail-a", position = { x = 453, y = 72 }, direction = 2 },
    })
  end
  return make_end({ position = { x = 453, y = 76 }, direction = 8 }, {
    { name = "straight-rail", position = { x = 453, y = 77 }, direction = 0 },
  })
end
local surface = { name = "nauvis" }
function surface.can_place_entity(spec) return spec.position.x ~= 999 end
function surface.create_entity(spec)
  created[#created + 1] = spec
  return { name = "entity-ghost", ghost_name = spec.inner_name, position = { x = spec.position.x, y = spec.position.y }, direction = spec.direction, valid = true }
end
function surface.find_entities_filtered(filter)
  if filter.position and math.floor(filter.position.x) == 453 and math.floor(filter.position.y) == 75 then
    return { stub }
  end
  return {}
end
game.surfaces = { nauvis = surface }
rails = dofile(MOD_PATH .. "/scripts/handlers/rails.lua")
