-- Perception handlers: survey_terrain / survey_resources / survey_infra / describe_prototype.
-- Ported from ../tools/mine_upgrade/survey_*.lua (broad scan + name filter, per-field pcall).
local common = require("scripts.common")

local M = {}

local function area_array(area)
  return { { x = area.left_top.x, y = area.left_top.y }, { x = area.right_bottom.x, y = area.right_bottom.y } }
end

local function require_area(params)
  if type(params) ~= "table" or type(params.area) ~= "table" then
    error("area is required: {left_top={x,y}, right_bottom={x,y}}")
  end
  local area, err = common.normalize_area(params.area)
  if not area then error(err) end
  return area
end

local function make_meta(surface, area, truncated, limit)
  return {
    surface = surface.name,
    area = area,
    tick = game.tick,
    truncated = truncated and true or false,
    limits = { entity_limit = limit },
  }
end

local function safe_get(fn)
  local ok, value = common.safe(fn)
  if ok then return value end
  return nil
end

local function entity_brief(e)
  local brief = { name = e.name, position = { x = e.position.x, y = e.position.y } }
  local direction = safe_get(function() return e.direction end)
  if type(direction) == "number" then brief.direction = direction end
  return brief
end

local function count_by_name(entities)
  local counts = {}
  for _, e in ipairs(entities or {}) do counts[e.name] = (counts[e.name] or 0) + 1 end
  local out = {}
  for name, count in pairs(counts) do out[#out + 1] = { name = name, count = count } end
  table.sort(out, function(a, b) return a.count > b.count or (a.count == b.count and a.name < b.name) end)
  return out
end

local function scan_entities(surface, area)
  local ok, found = common.safe(function()
    return surface.find_entities_filtered({ area = area_array(area) })
  end)
  if not ok then error(found) end
  return found or {}
end

local function nearest_entry(entries, near)
  if not near or #entries == 0 then return nil end
  local best, best_d
  for _, entry in ipairs(entries) do
    local d = common.distance(near.x, near.y, entry.position.x, entry.position.y)
    if not best_d or d < best_d then best, best_d = entry, d end
  end
  if best then return { entry = best, distance = best_d } end
  return nil
end

local function is_obstacle(name)
  return name:find("tree", 1, true) ~= nil or name:find("rock", 1, true) ~= nil
    or name:find("cliff", 1, true) ~= nil
end

function M.survey_terrain(params)
  local surface, err = common.resolve_surface(params and params.surface)
  if not surface then error(err) end
  local area = require_area(params)
  local limit = tonumber(params.limit) or 500

  local ok_tiles, tiles = common.safe(function()
    return surface.find_tiles_filtered({ area = area_array(area) })
  end)
  if not ok_tiles then error(tiles) end
  local tile_counts, water, cliff = {}, 0, 0
  for _, t in ipairs(tiles or {}) do
    tile_counts[t.name] = (tile_counts[t.name] or 0) + 1
    if t.name:find("water", 1, true) then water = water + 1 end
    if t.name:find("cliff", 1, true) then cliff = cliff + 1 end
  end
  local tile_list = {}
  for name, count in pairs(tile_counts) do tile_list[#tile_list + 1] = { name = name, count = count } end
  table.sort(tile_list, function(a, b) return a.count > b.count end)

  local entities = scan_entities(surface, area)
  local obstacles, truncated = {}, false
  for _, e in ipairs(entities) do
    if is_obstacle(e.name) then
      if #obstacles < limit then obstacles[#obstacles + 1] = entity_brief(e) else truncated = true end
    end
  end
  return {
    meta = make_meta(surface, area, truncated, limit),
    tiles = { water = water, cliff = cliff, counts = tile_list },
    census = count_by_name(entities),
    obstacles = obstacles,
  }
end

function M.survey_resources(params)
  local surface, err = common.resolve_surface(params and params.surface)
  if not surface then error(err) end
  local area = require_area(params)
  local limit = tonumber(params.limit) or 500
  local entities = scan_entities(surface, area)
  local by_name, list, truncated = {}, {}, false
  for _, e in ipairs(entities) do
    local amount = safe_get(function() return e.amount end)
    if type(amount) == "number" then
      local group = by_name[e.name]
      if not group then
        group = { name = e.name, tiles = 0, total_amount = 0, min_amount = math.huge, max_amount = -math.huge, points = {} }
        by_name[e.name] = group
      end
      group.tiles = group.tiles + 1
      group.total_amount = group.total_amount + amount
      group.min_amount = math.min(group.min_amount, amount)
      group.max_amount = math.max(group.max_amount, amount)
      group.points[#group.points + 1] = { x = e.position.x, y = e.position.y }
      if #list < limit then
        list[#list + 1] = { name = e.name, position = { x = e.position.x, y = e.position.y }, amount = amount }
      else truncated = true end
    end
  end
  local resources = {}
  for _, group in pairs(by_name) do
    resources[#resources + 1] = {
      name = group.name, tiles = group.tiles, total_amount = group.total_amount,
      min_amount = group.min_amount, max_amount = group.max_amount,
      bbox = common.bbox_of(group.points), tile_bbox = common.tile_bbox_of(group.points),
    }
  end
  table.sort(resources, function(a, b) return a.total_amount > b.total_amount end)
  return { meta = make_meta(surface, area, truncated, limit), resources = resources, list = list }
end

-- Chunked resource scan (P3 discovery primitive). Returns every resource
-- point in one area, but only from charted (explored) chunks: uncharted
-- chunks are reported, never scanned into the result, so discovery can
-- never leak fog-of-war information. A chunk is "observed" only when
-- is_chunk_charted answered true; unknown visibility is not observed.
function M.survey_resource_chunk(params)
  local surface, err = common.resolve_surface(params and params.surface)
  if not surface then error(err) end
  local area = require_area(params)
  local chunk_size = tonumber(params.chunk_size) or 32
  local wanted = params.resource_name
  local force = safe_get(function() return game.forces and game.forces.player end)
  local observed, uncharted, unknown = {}, {}, {}
  local observed_set = {}
  for _, c in ipairs(common.chunks_overlapping(area, chunk_size)) do
    local charted = common.is_chunk_charted(force, surface, c.x, c.y)
    if charted == true then
      observed[#observed + 1] = c; observed_set[c.x .. "," .. c.y] = true
    elseif charted == false then
      uncharted[#uncharted + 1] = c
    else
      unknown[#unknown + 1] = c
    end
  end
  local points, by_name = {}, {}
  for _, e in ipairs(scan_entities(surface, area)) do
    local amount = safe_get(function() return e.amount end)
    if type(amount) == "number" and (not wanted or e.name == wanted) then
      local tx, ty = common.tile_of(e.position.x, e.position.y)
      local cx, cy = common.chunk_of(tx, ty, chunk_size)
      if observed_set[cx .. "," .. cy] then
        points[#points + 1] = { name = e.name, position = { x = e.position.x, y = e.position.y },
          tile = { x = tx, y = ty }, amount = amount }
        local group = by_name[e.name]
        if not group then group = { name = e.name, tiles = 0, total_amount = 0, min_amount = math.huge, max_amount = -math.huge } by_name[e.name] = group end
        group.tiles = group.tiles + 1
        group.total_amount = group.total_amount + amount
        group.min_amount = math.min(group.min_amount, amount)
        group.max_amount = math.max(group.max_amount, amount)
      end
    end
  end
  local aggregates = {}
  for _, group in pairs(by_name) do
    aggregates[#aggregates + 1] = { name = group.name, tiles = group.tiles, total_amount = group.total_amount,
      min_amount = group.min_amount, max_amount = group.max_amount }
  end
  table.sort(aggregates, function(a, b) return a.total_amount > b.total_amount end)
  local visibility_status = "COMPLETE"
  if #uncharted > 0 then visibility_status = "PARTIAL" elseif #unknown > 0 then visibility_status = "UNKNOWN" end
  return {
    meta = make_meta(surface, area, false, 100000),
    chunk_size = chunk_size,
    visibility = { status = visibility_status, observed_chunks = observed,
      uncharted_chunks = uncharted, unknown_chunks = unknown },
    points = points, aggregates = aggregates,
  }
end

local function is_power_name(name)
  return name:find("electric-pole", 1, true) ~= nil or name == "substation"
    or name:find("solar", 1, true) ~= nil or name:find("steam", 1, true) ~= nil
    or name:find("accumulator", 1, true) ~= nil or name:find("reactor", 1, true) ~= nil
    or name:find("turbine", 1, true) ~= nil or name:find("boiler", 1, true) ~= nil
end

function M.survey_infra(params)
  local surface, err = common.resolve_surface(params and params.surface)
  if not surface then error(err) end
  local area = require_area(params)
  local limit = tonumber(params.limit) or 500
  local near = params.near
  local entities = scan_entities(surface, area)

  local rails, power, roboports, network_ids, truncated = {}, {}, {}, {}, false
  local nearest_rail, nearest_power
  local rail_total, power_total = 0, 0
  local force = safe_get(function() return game.forces and game.forces.player end)
    or safe_get(function() return entities[1] and entities[1].force end)
  for _, e in ipairs(entities) do
    if e.name:find("rail", 1, true) and not e.name:find("signal", 1, true) then
      rail_total = rail_total + 1
      if near and (not nearest_rail or common.distance(near.x, near.y, e.position.x, e.position.y) < nearest_rail.distance) then
        nearest_rail = { entry = entity_brief(e), distance = common.distance(near.x, near.y, e.position.x, e.position.y) }
      end
      if #rails < limit then rails[#rails + 1] = entity_brief(e) else truncated = true end
    end
    if is_power_name(e.name) then
      power_total = power_total + 1
      if near and (not nearest_power or common.distance(near.x, near.y, e.position.x, e.position.y) < nearest_power.distance) then
        nearest_power = { entry = entity_brief(e), distance = common.distance(near.x, near.y, e.position.x, e.position.y) }
      end
      if #power < limit then power[#power + 1] = entity_brief(e) else truncated = true end
    end
    local net_id = safe_get(function() return e.electric_network_id end)
    if type(net_id) == "number" and not network_ids[net_id] then
      network_ids[net_id] = true
    end
    if e.name == "roboport" then
      local energy = safe_get(function() return e.energy end)
      local entry = entity_brief(e)
      entry.energy = energy
      entry.powered = type(energy) == "number" and energy > 0
      entry.electric_network_id = net_id
      roboports[#roboports + 1] = entry
    end
  end
  local ids = {}
  for id in pairs(network_ids) do ids[#ids + 1] = id end
  table.sort(ids)

  local powered_roboports = {}
  for _, r in ipairs(roboports) do if r.powered then powered_roboports[#powered_roboports + 1] = r end end
  local powered_networks = safe_get(function()
    return force and force.logistic_networks and force.logistic_networks[surface.name]
  end) or {}
  local networks = {}
  for _, net in ipairs(powered_networks) do
    local entry = { network_id = safe_get(function() return net.network_id end) }
    if type(params.items) == "table" then
      entry.item_counts = {}
      for _, item in ipairs(params.items) do
        entry.item_counts[item] = safe_get(function() return net.get_item_count(item) end)
      end
    end
    networks[#networks + 1] = entry
  end
  local nearest_network
  local probe = near or { x = (area.left_top.x + area.right_bottom.x) / 2, y = (area.left_top.y + area.right_bottom.y) / 2 }
  local found_net = safe_get(function()
    return force and surface.find_logistic_network_by_position(probe, force)
  end)
  if found_net then nearest_network = { network_id = safe_get(function() return found_net.network_id end) } end

  return {
    meta = make_meta(surface, area, truncated, limit),
    rails = { count = rail_total, list = rails, nearest = nearest_rail },
    power = { count = power_total, network_ids = ids, list = power, nearest = nearest_power },
    roboports = { list = roboports, nearest_powered = nearest_entry(powered_roboports, near) },
    logistics = { networks = networks, nearest_network = nearest_network },
  }
end

-- Post-build inspection (P7): read-only census of built state in an area.
-- Raw fields only; status interpretation lives in Python verify.py.
local function inspect_entry(e)
  local entry = entity_brief(e)
  local net_id = safe_get(function() return e.electric_network_id end)
  if type(net_id) == "number" then entry.electric_network_id = net_id end
  local status = safe_get(function() return e.status end)
  if type(status) == "number" then entry.status = status end
  local energy = safe_get(function() return e.energy end)
  if type(energy) == "number" then entry.energy = energy end
  local ghost_name = safe_get(function() return e.ghost_name end)
  if type(ghost_name) == "string" then entry.ghost_name = ghost_name end
  local neighbours = safe_get(function() return e.belt_neighbours end)
  if type(neighbours) == "table" then
    entry.belt_neighbour_count = #neighbours
    -- Round-2 advisor P0: a bare count loses edge identity; keep the
    -- neighbour tiles (and direction where readable) so verify.py can walk
    -- observed directed edges instead of guessing from the plan.
    local nb_list = {}
    for _, nb in ipairs(neighbours) do
      if nb and nb.position then
        local brief = { x = nb.position.x, y = nb.position.y }
        local okn, nname = common.safe(function() return nb.name end)
        if okn and type(nname) == "string" then brief.name = nname end
        local okd, ndir = common.safe(function() return nb.direction end)
        if okd and type(ndir) == "number" then brief.direction = ndir end
        nb_list[#nb_list + 1] = brief
      end
    end
    if #nb_list > 0 then entry.belt_neighbours = nb_list end
  end
  -- underground-belt identity (codex review P1: verify must compare mate
  -- identity, not just tile presence)
  local ug_type = safe_get(function() return e.belt_to_ground_type end)
  if type(ug_type) == "string" then entry.ug_type = ug_type end
  local ug_nb = safe_get(function() return e.underground_belt_neighbour end)
  if ug_nb ~= nil and type(ug_nb) == "table" and ug_nb.position ~= nil then
    entry.ug_mate = { x = ug_nb.position.x, y = ug_nb.position.y }
  end
  return entry
end

function M.inspect_build(params)
  local surface, err = common.resolve_surface(params and params.surface)
  if not surface then error(err) end
  local area = require_area(params)
  local limit = tonumber(params.limit) or 500
  local entities = scan_entities(surface, area)
  local drills, belts, poles, roboports, ghosts, other = {}, {}, {}, {}, {}, {}
  local truncated = false
  for _, e in ipairs(entities) do
    local bucket
    if e.name == "entity-ghost" then bucket = ghosts
    elseif e.name:find("mining-drill", 1, true) then bucket = drills
    elseif e.name:find("transport-belt", 1, true) or e.name:find("underground-belt", 1, true) then bucket = belts
    elseif e.name == "roboport" then bucket = roboports
    elseif is_power_name(e.name) then bucket = poles
    else bucket = other end
    if #bucket < limit then bucket[#bucket + 1] = inspect_entry(e) else truncated = true end
  end
  return {
    meta = make_meta(surface, area, truncated, limit),
    drills = drills, belts = belts, poles = poles, roboports = roboports,
    ghosts = ghosts, other = other,
    counts = { drills = #drills, belts = #belts, poles = #poles,
      roboports = #roboports, ghosts = #ghosts, other = #other },
  }
end

-- mining_area / max_distance are data-stage only in some versions: read
-- them opportunistically (safe_get -> nil when absent), never assume.
local PROTO_FIELDS = { "name", "type", "energy_usage", "mining_speed", "max_distance", "mining_area",
  "belt_to_ground_type", "construction_radius", "logistic_radius" }

local function extract_selection_box(box)
  if type(box) ~= "table" then return nil end
  local lt, rb = box.left_top, box.right_bottom
  if type(lt) ~= "table" or type(rb) ~= "table" then return nil end
  if type(lt.x) ~= "number" or type(lt.y) ~= "number" or type(rb.x) ~= "number" or type(rb.y) ~= "number" then
    return nil
  end
  return { left_top = { x = lt.x, y = lt.y }, right_bottom = { x = rb.x, y = rb.y } }
end

local function extract_box(proto, field)
  local box = safe_get(function() return proto[field] end)
  return extract_selection_box(box)
end

local function extract_prototype(proto)
  if proto == nil then return nil end
  local out = {}
  for _, field in ipairs(PROTO_FIELDS) do
    local value = safe_get(function() return proto[field] end)
    if type(value) == "number" or type(value) == "string" or type(value) == "boolean" then
      out[field] = value
    end
  end
  local selection_box = extract_box(proto, "selection_box")
  if selection_box then out.selection_box = selection_box end
  local collision_box = extract_box(proto, "collision_box")
  if collision_box then out.collision_box = collision_box end
  return out
end

function M.describe_prototype(params)
  if type(params) ~= "table" or type(params.name) ~= "string" then
    error("name is required")
  end
  -- 2.1: prototypes is a LuaPrototypes userdata; entity table is
  -- prototypes.entity[name] (entity_prototypes does not exist). Fall back
  -- to the legacy key for fake/other-version harnesses.
  local proto = safe_get(function()
    if prototypes == nil then return nil end
    local entities = safe_get(function() return prototypes.entity end)
    if entities then return entities[params.name] end
    local legacy = safe_get(function() return prototypes.entity_prototypes end)
    return legacy and legacy[params.name] or nil
  end)
  local facts = extract_prototype(proto)
  if facts then return { name = params.name, source = "prototypes.entity", facts = facts } end
  local surface, err = common.resolve_surface(params.surface)
  if not surface or not params.area then
    error("prototype not found in prototypes.entity; pass area to scan for an instance")
  end
  local area, aerr = common.normalize_area(params.area)
  if not area then error(aerr) end
  for _, e in ipairs(scan_entities(surface, area)) do
    if e.name == params.name then
      local instance_proto = safe_get(function() return e.prototype end)
      local result = { name = params.name, source = "instance", position = { x = e.position.x, y = e.position.y }, facts = extract_prototype(instance_proto) }
      local box = safe_get(function() return e.selection_box end)
      if box then
        result.selection_box = { left_top = { x = box.left_top.x, y = box.left_top.y }, right_bottom = { x = box.right_bottom.x, y = box.right_bottom.y } }
      end
      return result
    end
  end
  error("prototype not found: " .. params.name)
end

function M.register(dispatch)
  dispatch.register("survey_terrain", M.survey_terrain)
  dispatch.register("survey_resources", M.survey_resources)
  dispatch.register("survey_resource_chunk", M.survey_resource_chunk)
  dispatch.register("survey_infra", M.survey_infra)
  dispatch.register("describe_prototype", M.describe_prototype)
  dispatch.register("inspect_build", M.inspect_build)
end

return M

