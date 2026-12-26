-- Station handlers: configure_station_chain / wire_connect / set_trains_limit.
-- Ported from ../tools/mine_upgrade/hub_config_fixed.lua + hub_wire_fixed.lua.
-- Traps enforced here (docs/03-pitfalls.md V/Q): combinator parameters are
-- written as ONE whole table (per-field writes silently no-op); get_or_create_
-- control_behavior (lazy); dot-call connect_to + is_connected_to is the only
-- trustworthy wiring truth (return values lie); retry wiring with false.
local common = require("scripts.common")

local M = {}

-- Nearest entity of `name` within radius. Reported positions snap oddly
-- (a combinator created at y=320.5 reports y=321), so floor equality misses;
-- nearest-by-distance within radius is robust. Pitfall K: broad scan + name filter.
local function find_by_name(surface, position, name, radius)
  local ok, found = common.safe(function()
    return surface.find_entities_filtered({ position = position, radius = radius or 1.5 })
  end)
  if not ok then return nil end
  -- Exact coordinate match wins (callers pass probe-reported .5 positions);
  -- otherwise nearest within radius. Combinators sit 1 tile apart, so a plain
  -- nearest search ties on integer query points.
  for _, e in ipairs(found or {}) do
    if e.name == name and e.position and e.position.x == position.x and e.position.y == position.y then
      return e
    end
  end
  local best, best_d
  for _, e in ipairs(found or {}) do
    if e.name == name and e.position then
      local d = common.pos_distance(e.position, position)
      if not best_d or d < best_d then best, best_d = e, d end
    end
  end
  return best
end

local function find_stop(surface, params)
  if params.stop_name then
    local ok, found = common.safe(function()
      return surface.find_entities_filtered({ area = {{ x = params.stop_position.x - 60, y = params.stop_position.y - 60 }, { x = params.stop_position.x + 60, y = params.stop_position.y + 60 }} })
    end)
    if ok then
      for _, e in ipairs(found or {}) do
        if e.name == "train-stop" and e.backer_name == params.stop_name then return e end
      end
    end
    return nil
  end
  return find_by_name(surface, params.stop_position, "train-stop", 1.5)
end

local function v(name) return { type = "virtual", name = name } end
local function red_only() return { red = true, green = false } end

local function wire_link(from_entity, from_id, to_entity, to_id)
  local ok, a = common.safe(function() return from_entity.get_wire_connector(from_id, true) end)
  if not ok then return { ok = false, error = tostring(a) } end
  local ok2, b = common.safe(function() return to_entity.get_wire_connector(to_id, true) end)
  if not ok2 then return { ok = false, error = tostring(b) } end
  local ok3, _ = common.safe(function() return a.connect_to(b, false) end)
  if not ok3 then return { ok = false, error = tostring(_) } end
  local ok4, connected = common.safe(function() return a.is_connected_to(b) end)
  return { ok = ok4 and connected == true, connected = ok4 and connected or nil }
end

local function comb_readback(cb)
  local ok, p = common.safe(function() return cb.parameters end)
  if not ok or type(p) ~= "table" then return nil end
  local function sig(s) if type(s) == "table" then return s.name end return nil end
  return {
    operation = p.operation,
    second_constant = p.second_constant,
    first_signal = sig(p.first_signal),
    output_signal = sig(p.output_signal),
  }
end

function M.configure_station_chain(params)
  local surface, err = common.resolve_surface(params and params.surface)
  if not surface then error(err) end
  if type(params) ~= "table" or not params.c2_position or not params.c1_position or not params.stop_position then
    error("c2_position, c1_position and stop_position are required")
  end
  if type(params.threshold) ~= "number" or params.threshold <= 0 then
    error("threshold must be a positive number")
  end
  -- Radius 1.5: combinators report .5 coordinates, so an integer query point
  -- is 0.707 away; floor matching still prevents picking a neighbour.
  local c2 = find_by_name(surface, params.c2_position, "arithmetic-combinator", 1.5)
  local c1 = find_by_name(surface, params.c1_position, "arithmetic-combinator", 1.5)
  local stop = find_stop(surface, params)
  if not c2 or not c1 or not stop then
    error("station chain entities not found: c2=" .. tostring(c2 ~= nil) .. " c1=" .. tostring(c1 ~= nil) .. " stop=" .. tostring(stop ~= nil))
  end
  local ore = params.ore or "iron-ore"
  local result = {
    dry_run = params.dry_run ~= false,
    located = { c2 = { position = { x = c2.position.x, y = c2.position.y } }, c1 = { position = { x = c1.position.x, y = c1.position.y } }, stop = { position = { x = stop.position.x, y = stop.position.y }, name = stop.backer_name } },
    intended = {
      c2 = { operation = "+", second_constant = 1, first_signal = ore, output_signal = "signal-0" },
      c1 = { operation = "/", second_constant = params.threshold, first_signal = "signal-0", output_signal = "signal-P" },
      stop = { set_priority = true, priority_signal = "signal-P" },
    },
  }
  if result.dry_run then
    result.status = "preview"
    return result
  end
  local ok2, cb2 = common.safe(function() return c2.get_or_create_control_behavior() end)
  local ok1, cb1 = common.safe(function() return c1.get_or_create_control_behavior() end)
  local oks, scb = common.safe(function() return stop.get_or_create_control_behavior() end)
  if not (ok2 and ok1 and oks) then error("get_or_create_control_behavior failed") end
  local okw = common.safe(function()
    cb2.parameters = {
      first_signal = { name = ore }, operation = "+", second_constant = 1,
      output_signal = v("signal-0"),
      first_signal_networks = red_only(), second_signal_networks = red_only(),
    }
    cb1.parameters = {
      first_signal = v("signal-0"), operation = "/", second_constant = params.threshold,
      output_signal = v("signal-P"),
      first_signal_networks = red_only(), second_signal_networks = red_only(),
    }
    scb.set_priority = true
    scb.priority_signal = v("signal-P")
    scb.set_trains_limit = false
    scb.trains_limit_signal = v("signal-L")
    scb.send_to_train = true
    scb.read_from_train = false
    scb.read_trains_count = false
    scb.trains_count_signal = v("signal-C")
  end)
  if not okw then error("writing control behavior failed: " .. tostring(okw)) end
  result.readback = { c2 = comb_readback(cb2), c1 = comb_readback(cb1) }
  local okp, prio = common.safe(function() return scb.set_priority end)
  result.readback.stop_set_priority = okp and prio or nil
  local okg, sigs = common.safe(function() return stop.get_signals(defines.wire_connector_id.circuit_red) or {} end)
  if okg then
    local list = {}
    for _, sg in ipairs(sigs) do list[#list + 1] = { name = sg.signal.name, count = sg.count } end
    result.stop_signals = list
  end
  result.links = {}
  if params.wire ~= false then
    for _, chest_entry in ipairs(params.chests or {}) do
      local chest_pos = chest_entry.position or chest_entry
      local chest = find_by_name(surface, chest_pos, "storage-chest", 1.5)
        or find_by_name(surface, chest_pos, "steel-chest", 1.5)
        or find_by_name(surface, chest_pos, "buffer-chest", 1.5)
      if chest then
        local link = wire_link(chest, 1, c2, 1)
        result.links[#result.links + 1] = { from = "chest", to = "c2", ok = link.ok, connected = link.connected, error = link.error }
      else
        result.links[#result.links + 1] = { from = "chest", to = "c2", ok = false, error = "chest not found" }
      end
    end
    local link2 = wire_link(c2, 3, c1, 1)
    result.links[#result.links + 1] = { from = "c2", to = "c1", ok = link2.ok, connected = link2.connected, error = link2.error }
    local link3 = wire_link(c1, 3, stop, 1)
    result.links[#result.links + 1] = { from = "c1", to = "stop", ok = link3.ok, connected = link3.connected, error = link3.error }
  end
  local all_links_ok = true
  for _, l in ipairs(result.links) do if not l.ok then all_links_ok = false end end
  local rb = result.readback
  result.verified = rb.c2 ~= nil and rb.c1 ~= nil
    and rb.c2.operation == "+" and rb.c2.second_constant == 1 and rb.c2.output_signal == "signal-0"
    and rb.c1.operation == "/" and rb.c1.second_constant == params.threshold and rb.c1.output_signal == "signal-P"
    and result.readback.stop_set_priority == true
    and all_links_ok
  result.status = result.verified and "configured" or "failed"
  return result
end

function M.wire_connect(params)
  local surface, err = common.resolve_surface(params and params.surface)
  if not surface then error(err) end
  if type(params) ~= "table" or not params.from or not params.to then error("from and to are required") end
  local a = find_by_name(surface, params.from.position, params.from.name or "arithmetic-combinator", 1.5)
    or find_by_name(surface, params.from.position, "train-stop", 1.5)
    or find_by_name(surface, params.from.position, "constant-combinator", 1.5)
    or find_by_name(surface, params.from.position, "storage-chest", 0.5)
  local b = find_by_name(surface, params.to.position, params.to.name or "arithmetic-combinator", 1.5)
    or find_by_name(surface, params.to.position, "train-stop", 1.5)
    or find_by_name(surface, params.to.position, "constant-combinator", 1.5)
    or find_by_name(surface, params.to.position, "storage-chest", 0.5)
  if not a or not b then error("wire endpoints not found") end
  if params.dry_run ~= false then
    return { dry_run = true, status = "preview", from = { name = a.name, position = { x = a.position.x, y = a.position.y } }, to = { name = b.name, position = { x = b.position.x, y = b.position.y } } }
  end
  local link = wire_link(a, params.from.connector_id or 1, b, params.to.connector_id or 1)
  return { dry_run = false, status = link.ok and "connected" or "failed", verified = link.ok == true, link = link }
end

function M.set_trains_limit(params)
  local surface, err = common.resolve_surface(params and params.surface)
  if not surface then error(err) end
  if type(params) ~= "table" or not params.stop_position then error("stop_position is required") end
  local stop = find_stop(surface, params)
  if not stop then error("train-stop not found") end
  local _, old = common.safe(function() return stop.trains_limit end)
  local result = { dry_run = params.dry_run ~= false, stop = { position = { x = stop.position.x, y = stop.position.y }, name = stop.backer_name }, old_limit = old }
  if result.dry_run then result.status = "preview"; return result end
  if params.limit ~= nil and params.limit <= 0 then error("limit must be positive (use nil for no limit)") end
  local ok, _ = common.safe(function() stop.trains_limit = params.limit end)
  if not ok then error("writing trains_limit failed: " .. tostring(_)) end
  local _, new_limit = common.safe(function() return stop.trains_limit end)
  result.new_limit = new_limit
  result.verified = result.new_limit == params.limit
  result.status = result.verified and "set" or "failed"
  return result
end


-- Read-only chain inspection: one pass over chest line -> C2 in/out -> C1 in/out -> stop.
-- circuit_* connectors are the input-side segment; combinator outputs live on
-- combinator_output_* (pitfall Q). Configuration truth is cb.parameters.
local function signal_list(entity, connector_id)
  local ok, sigs = common.safe(function() return entity.get_signals(connector_id) or {} end)
  if not ok then return nil end
  local out = {}
  for _, sg in ipairs(sigs) do out[#out + 1] = { name = sg.signal.name, count = sg.count } end
  return out
end

local function signal_count(list, name)
  if type(list) ~= "table" then return nil end
  for _, sg in ipairs(list) do if sg.name == name then return sg.count end end
  return nil
end

function M.inspect_signal_chain(params)
  local surface, err = common.resolve_surface(params and params.surface)
  if not surface then error(err) end
  if type(params) ~= "table" or not params.c2_position or not params.c1_position or not params.stop_position then
    error("c2_position, c1_position and stop_position are required")
  end
  -- Radius 1.5: combinators report .5 coordinates, so an integer query point
  -- is 0.707 away; floor matching still prevents picking a neighbour.
  local c2 = find_by_name(surface, params.c2_position, "arithmetic-combinator", 1.5)
  local c1 = find_by_name(surface, params.c1_position, "arithmetic-combinator", 1.5)
  local stop = find_stop(surface, params)
  if not c2 or not c1 or not stop then error("station chain entities not found") end
  local ore = params.ore or "iron-ore"
  local result = {
    meta = { surface = surface.name, tick = game.tick },
    c2 = { position = { x = c2.position.x, y = c2.position.y }, input = signal_list(c2, defines.wire_connector_id.circuit_red), output = signal_list(c2, defines.wire_connector_id.combinator_output_red) },
    c1 = { position = { x = c1.position.x, y = c1.position.y }, input = signal_list(c1, defines.wire_connector_id.circuit_red), output = signal_list(c1, defines.wire_connector_id.combinator_output_red) },
    stop = { position = { x = stop.position.x, y = stop.position.y }, name = stop.backer_name, signals = signal_list(stop, defines.wire_connector_id.circuit_red) },
  }
  local ok2, cb2 = common.safe(function() return c2.get_or_create_control_behavior() end)
  if ok2 then result.c2.parameters = comb_readback(cb2) end
  local ok1, cb1 = common.safe(function() return c1.get_or_create_control_behavior() end)
  if ok1 then result.c1.parameters = comb_readback(cb1) end
  local oks, scb = common.safe(function() return stop.get_or_create_control_behavior() end)
  if oks then
    local _, prio = common.safe(function() return scb.set_priority end)
    result.stop.set_priority = prio
    result.stop.trains_limit = common.safe(function() return stop.trains_limit end)
  end
  result.chests = {}
  for _, entry in ipairs(params.chests or {}) do
    local pos = entry.position or entry
    local chest = find_by_name(surface, pos, "storage-chest", 1.5)
      or find_by_name(surface, pos, "steel-chest", 1.5)
      or find_by_name(surface, pos, "buffer-chest", 1.5)
    if chest then
      result.chests[#result.chests + 1] = { position = { x = chest.position.x, y = chest.position.y }, signals = signal_list(chest, defines.wire_connector_id.circuit_red) }
    end
  end
  if type(params.threshold) == "number" and params.threshold > 0 then
    local ore_in = signal_count(result.c2.input, ore)
    if ore_in ~= nil then
      local expected = math.floor((ore_in + 1) / params.threshold)
      local actual = signal_count(result.stop.signals, "signal-P") or 0
      result.formula_check = { ore_in = ore_in, threshold = params.threshold, expected_P = expected, actual_P = actual, ok = expected == actual }
    end
  end
  return result
end


-- Constant combinator (2.1): no cb.parameters/signals any more. It uses
-- logistic sections: cb.add_section()/get_section(i), then section.set_slot(i,
-- {value={type,name,quality}, min=count, max=count}). min != 0 requires a
-- quality for item/fluid signals (verified live 2026-12-24: max-only stored
-- but did not emit; min+max+quality=normal emitted iron-ore=19200).
local function const_section_dump(sec)
  if not sec then return nil end
  local out = {}
  local ok, filters = common.safe(function() return sec.filters end)
  if ok and type(filters) == "table" then
    for _, f in ipairs(filters) do
      local v = f.value
      out[#out + 1] = { name = type(v) == "table" and v.name or v, min = f.min, max = f.max }
    end
  end
  return out
end

function M.set_constant_combinator(params)
  local surface, err = common.resolve_surface(params and params.surface)
  if not surface then error(err) end
  if type(params) ~= "table" or not params.position then error("position is required") end
  if type(params.signals) ~= "table" then error("signals is required") end
  local ent = find_by_name(surface, params.position, "constant-combinator", 1.5)
  if not ent then error("constant-combinator not found") end
  local result = {
    dry_run = params.dry_run ~= false,
    position = { x = ent.position.x, y = ent.position.y },
    intended = params.signals,
  }
  local okcb, cb = common.safe(function() return ent.get_or_create_control_behavior() end)
  if not okcb then error("get_or_create_control_behavior failed") end
  local _, sec0 = common.safe(function() return cb.get_section(1) end)
  local _, scount = common.safe(function() return cb.sections_count end)
  result.current = { sections_count = scount, filters = const_section_dump(sec0) }
  if result.dry_run then result.status = "preview"; return result end
  local sec = sec0
  if not sec then
    local ok, added = common.safe(function() return cb.add_section() end)
    if not ok or not added then error("add_section failed") end
    sec = added
  end
  -- Clear existing slots high-to-low, then write requested signals.
  local n = sec.filters_count or 0
  for i = n, 1, -1 do common.safe(function() sec.clear_slot(i) end) end
  for i, sig in ipairs(params.signals) do
    local value = { name = sig.name }
    if sig.type then value.type = sig.type end
    if (not sig.type or sig.type == "item" or sig.type == "fluid") then value.quality = "normal" end
    local ok, res = common.safe(function()
      return sec.set_slot(i, { value = value, min = sig.count, max = sig.count })
    end)
    if not ok then error("set_slot " .. i .. " failed: " .. tostring(res)) end
  end
  result.readback = const_section_dump(sec)
  local verified = type(result.readback) == "table" and #result.readback == #params.signals
  if verified then
    for i, sig in ipairs(params.signals) do
      if result.readback[i].name ~= sig.name or result.readback[i].min ~= sig.count or result.readback[i].max ~= sig.count then verified = false end
    end
  end
  result.verified = verified
  result.status = verified and "set" or "failed"
  return result
end

function M.register(dispatch)
  dispatch.register("configure_station_chain", M.configure_station_chain)
  dispatch.register("wire_connect", M.wire_connect)
  dispatch.register("set_trains_limit", M.set_trains_limit)
  dispatch.register("inspect_signal_chain", M.inspect_signal_chain)
  dispatch.register("set_constant_combinator", M.set_constant_combinator)
end

return M
