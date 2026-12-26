
game = { tick = 999, forces = { player = {} } }
defines = { wire_type = { red = 2, green = 3 }, wire_connector_id = { circuit_red = 1, circuit_green = 2, combinator_output_red = 3 } }
local function make_connector(owner, id)
  local c = { owner = owner, id = id, links = {} }
  function c.connect_to(target, reach) c.links[target] = true; return true end
  function c.is_connected_to(target) return c.links[target] == true end
  return c
end
local function make_entity(name, x, y, extra)
  local e = { name = name, position = { x = x, y = y }, connectors = {} }
  function e.get_wire_connector(id, create)
    if not e.connectors[id] then e.connectors[id] = make_connector(e, id) end
    return e.connectors[id]
  end
  for k, v in pairs(extra or {}) do e[k] = v end
  return e
end
local cb2, cb1 = {}, {}
local c2 = make_entity("arithmetic-combinator", 10.5, 10.5)
function c2.get_or_create_control_behavior() return cb2 end
function c2.get_signals(id) if id == 1 then return { { signal = { name = "iron-ore" }, count = 19200 } } end if id == 3 then return { { signal = { name = "signal-0" }, count = 19201 } } end return {} end
local c1 = make_entity("arithmetic-combinator", 11.5, 10.5)
function c1.get_or_create_control_behavior() return cb1 end
function c1.get_signals(id) if id == 1 then return { { signal = { name = "signal-0" }, count = 19201 } } end if id == 3 then return { { signal = { name = "signal-P" }, count = 20 } } end return {} end
local stop = make_entity("train-stop", 20, 20, { backer_name = "test stop", trains_limit = 4294967295 })
function stop.get_or_create_control_behavior() return stop.cb or (function() stop.cb = {}; return stop.cb end)() end
function stop.get_signals(id) return { { signal = { name = "signal-P" }, count = 20 } } end
local chest = make_entity("storage-chest", 9.5, 10.5)

local function make_section(index)
  local sec = { index = index, slots = {} }
  function sec.set_slot(i, filter)
    sec.slots[i] = { value = filter.value, min = filter.min, max = filter.max }
    return nil
  end
  function sec.clear_slot(i) sec.slots[i] = nil end
  return setmetatable(sec, { __index = function(s, k)
    if k == "filters" then local out = {}; for i = 1, #s.slots do if s.slots[i] then out[#out + 1] = s.slots[i] end end return out end
    if k == "filters_count" then local n = 0; for _ in pairs(s.slots) do n = n + 1 end return n end
    return rawget(s, k)
  end })
end
local cc_cb = { sections = {} }
function cc_cb.get_section(i) return cc_cb.sections[i] end
function cc_cb.add_section()
  local sec = make_section(#cc_cb.sections + 1)
  cc_cb.sections[#cc_cb.sections + 1] = sec
  return sec
end
setmetatable(cc_cb, { __index = function(s, k)
  if k == "sections_count" then return #s.sections end
  return rawget(s, k)
end })
local cc = make_entity("constant-combinator", 12.5, 10.5)
function cc.get_or_create_control_behavior() return cc_cb end
local surface = { name = "nauvis" }
function surface.find_entities_filtered(filter)
  if filter.position then
    local out = {}
    for _, e in ipairs({ c2, c1, stop, chest, cc }) do
      local dx, dy = e.position.x - filter.position.x, e.position.y - filter.position.y
      if math.sqrt(dx * dx + dy * dy) <= (filter.radius or 0.5) then out[#out + 1] = e end
    end
    return out
  end
  return { c2, c1, stop, chest, cc }
end
game.surfaces = { nauvis = surface }
station = dofile(MOD_PATH .. "/scripts/handlers/station.lua")
