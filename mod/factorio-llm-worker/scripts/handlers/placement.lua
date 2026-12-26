-- Placement handlers: place_ghost_checked / build_plan_ghosts.
-- Ported from ../tools/mine_upgrade/phase1_bootstrap_ghosts.lua and phase2_r4_route_ghosts.lua.
-- Stateless + idempotent: preview (dry_run) -> apply(items); existing ghost/entity at the
-- exact spot is reported as 'exists' and skipped. Never spawn real entities.
local common = require("scripts.common")

local M = {}

local function resolve_force(name)
  local ok, force = common.safe(function() return game.forces[name or "player"] end)
  if not ok or not force then error("unknown force: " .. tostring(name or "player")) end
  return force
end

local function safe_get(fn)
  local ok, value = common.safe(fn)
  if ok then return value end
  return nil
end

local function validate_item(item)
  if type(item) ~= "table" or type(item.name) ~= "string" or type(item.position) ~= "table"
    or type(item.position.x) ~= "number" or type(item.position.y) ~= "number" then
    error("item needs {name, position={x,y}}")
  end
  -- Underground belts are single entities with two typed ends: an
  -- "input" (entry) and an "output" (exit). Untyped ends both default
  -- to input and never pair (probed 2026-12-26). Reject garbage types
  -- early instead of placing a ghost that can never connect.
  if item.type ~= nil and (item.type ~= "input" and item.type ~= "output") then
    error("item.type must be 'input' or 'output', got: " .. tostring(item.type))
  end
  return item
end

local function can_place(surface, force, item)
  local spec = { name = item.name, position = item.position, force = force }
  if type(item.direction) == "number" then spec.direction = item.direction end
  local ok, res = common.safe(function() return surface.can_place_entity(spec) end)
  if not ok then return false, res end
  return common.can_place_ok(ok, res)
end

-- Factorio reports placed entity positions offset by +0.5 from the requested
-- integer tile coordinate (pitfall P), e.g. requested (930, 340) is reported
-- as (930.5, 340.5). Matching by floor() identifies the tile unambiguously:
-- a plain 0.5 tolerance would also match the neighbouring tile's ghost
-- (930.5 is 0.5 away from both 930 and 931). Direction must match exactly.
local function same_tile(a, b)
  return math.floor(a.x) == math.floor(b.x) and math.floor(a.y) == math.floor(b.y)
end

local function direction_matches(item, entity)
  if type(item.direction) ~= "number" then return true end
  if type(entity.direction) ~= "number" then return true end
  return entity.direction == item.direction
end

-- Multi-tile entities (e.g. the 3x3 roboport) report a CENTER position, so
-- floor-tile equality never matches even when the footprint covers the
-- requested tile (live block 2026-12-26: built roboport at 544,-89 vs plan
-- item 543.5,-89.5). Match by selection_box footprint as a fallback.
-- Factorio 2.x selection_box is {left_top={x,y}, right_bottom={x,y}} in
-- ABSOLUTE tile coordinates (probed live 2026-12-26); the 1.x
-- {left_x, right_x, top, bottom} relative form is also accepted.
local function tile_in_footprint(pos, entity)
  local ok, box = common.safe(function() return entity.selection_box end)
  if not ok or not box then return false end
  if not entity.position then return false end
  if type(box.left_top) == "table" and type(box.right_bottom) == "table" then
    return pos.x >= box.left_top.x and pos.x <= box.right_bottom.x
       and pos.y >= box.left_top.y and pos.y <= box.right_bottom.y
  end
  if type(box.left_x) ~= "number" then return false end
  return pos.x >= entity.position.x + box.left_x and pos.x <= entity.position.x + box.right_x
     and pos.y >= entity.position.y + box.top and pos.y <= entity.position.y + box.bottom
end

-- Underground-belt ends carry a type (input/output). If the item asks
-- for a type and the existing entity reports a DIFFERENT one, the
-- existing end is wrong and must NOT be reported as 'exists' (it would
-- silently leave an unpaired ghost in place). Round-2 advisor: when the
-- item REQUIRES a type but the entity cannot report one, the match is
-- unverified -- do not count it as 'exists'.
local function end_type_matches(item, entity)
  if item.type == nil then return true end
  local ok, bt = common.safe(function() return entity.belt_to_ground_type end)
  if not ok or bt == nil then return false end
  return bt == item.type
end

-- match_kind: "tile" = exact floor-tile identity; "footprint" = only the
-- selection box covers the point (multi-tile entities report a CENTER
-- position). Footprint matches are a weaker identity: round-2 advisor
-- flagged them as able to hide a real collision on a different anchor.
local function find_existing(surface, force, item)
  local ok, found = common.safe(function()
    return surface.find_entities_filtered({ position = item.position, radius = 1.5 })
  end)
  if not ok then return nil end
  for _, e in ipairs(found or {}) do
    local force_ok = true
    if e.force then
      local okf, fname = common.safe(function() return e.force.name end)
      force_ok = okf and fname == force.name
    end
    if force_ok and e.position and direction_matches(item, e) then
      local exact = same_tile(e.position, item.position)
      local covered = (not exact) and tile_in_footprint(item.position, e) or false
      if exact or covered then
        local kind = exact and "tile" or "footprint"
        if e.name == item.name and end_type_matches(item, e) then
          return { kind = "entity", entity = e, match_kind = kind }
        end
        if e.name == "entity-ghost" then
          local ok, inner = common.safe(function() return e.ghost_name end)
          if not ok then inner = nil end
          if inner == item.name and end_type_matches(item, e) then
            return { kind = "ghost", entity = e, match_kind = kind }
          end
        end
      end
    end
  end
  return nil
end

local function place_one(surface, force, item, dry_run)
  validate_item(item)
  -- Existence check runs in BOTH modes (advisor P1 fix, 2026-12-26).
  -- Round-2 advisor: a footprint-only match is weak identity. It counts as
  -- 'exists' ONLY when the engine also refuses placement there (can_place
  -- false proves the tile is genuinely occupied); otherwise we fall through
  -- so a genuine preview/blocked verdict is not masked.
  local existing = find_existing(surface, force, item)
  local result = { item = item, can_place = can_place(surface, force, item) }
  if existing then
    if existing.match_kind == "tile" then
      result.status = "exists"
      result.existing_kind = existing.kind
      result.verified = true
      return result
    end
    if not result.can_place then
      result.status = "exists"
      result.existing_kind = existing.kind
      result.existing_match = "footprint"
      result.verified = false
      return result
    end
    -- footprint covers the point but placement is allowed: not an identity
    -- match; continue as a normal preview/apply.
  end
  if dry_run then
    result.status = result.can_place and "preview" or "blocked"
    result.verified = false
    return result
  end
  if not result.can_place then
    result.status = "blocked"
    result.verified = false
    return result
  end
  local spec = { name = "entity-ghost", inner_name = item.name, position = item.position, force = force }
  if type(item.direction) == "number" then spec.direction = item.direction end
  if type(item.type) == "string" then spec.type = item.type end
  local ok, ghost = common.safe(function() return surface.create_entity(spec) end)
  if not ok or not ghost or not ghost.valid then
    result.status = "failed"
    result.error = ok and "create_entity returned no valid ghost" or tostring(ghost)
    result.verified = false
    return result
  end
  result.status = "placed"
  result.placed_position = { x = ghost.position.x, y = ghost.position.y }
  if type(ghost.direction) == "number" then result.placed_direction = ghost.direction end
  result.drift = not same_tile(ghost.position, item.position)
    or (type(item.direction) == "number" and ghost.direction ~= item.direction)
  result.verified = not result.drift
  return result
end

function M.place_ghost_checked(params)
  local surface, err = common.resolve_surface(params and params.surface)
  if not surface then error(err) end
  local force = resolve_force(params and params.force)
  return place_one(surface, force, params and params.item, params and params.dry_run ~= false)
end

function M.build_plan_ghosts(params)
  local surface, err = common.resolve_surface(params and params.surface)
  if not surface then error(err) end
  if type(params) ~= "table" or type(params.items) ~= "table" then error("items is required") end
  local force = resolve_force(params.force)
  local dry_run = params.dry_run ~= false
  local results, materials = {}, {}
  -- codex review P1: underground-belt pairs are applied as GROUPS. If one
  -- end fails or its readback disagrees, the whole group's created ghosts
  -- are rolled back so a half-placed belt can never linger.
  local DIRV = { [0] = { 0, -1 }, [4] = { 1, 0 }, [8] = { 0, 1 }, [12] = { -1, 0 } }
  local consumed = {}
  local function _key(item)
    return tostring(item.position.x) .. "," .. tostring(item.position.y)
  end
  -- Pair pre-pass (round-2 advisor P1): index the WHOLE batch by explicit
  -- (name, direction, floor-tile) before any mutation, and pair input/output
  -- ends by prototype+direction+2-tile offset. Unmatched typed ends are
  -- rejected up front (failed status) instead of being placed as orphans.
  local function _floor_tile(item)
    return math.floor(item.position.x) .. "," .. math.floor(item.position.y)
  end
  local function _pair_key(item)
    return tostring(item.name) .. "|" .. tostring(item.direction) .. "|" .. _floor_tile(item)
  end
  local by_pair_key = {}
  for _, item in ipairs(params.items) do
    if type(item) == "table" and item.type ~= nil then
      by_pair_key[_pair_key(item)] = item
    end
  end
  local function _partner_of(item)
    if type(item) ~= "table" or item.type ~= "input" and item.type ~= "output" then return nil end
    if type(item.direction) ~= "number" then return nil end
    local dv = DIRV[item.direction]
    if not dv then return nil end
    -- input looks +2 tiles ahead for its output; output looks -2 tiles back
    -- for its input (round-2 advisor: do not assume input-first ordering).
    local sign = item.type == "input" and 1 or -1
    local want_type = item.type == "input" and "output" or "input"
    local mx = math.floor(item.position.x + sign * 2 * dv[1] + 0.5)
    local my = math.floor(item.position.y + sign * 2 * dv[2] + 0.5)
    -- key format must match _pair_key: name|direction|floor-tile
    local wanted = tostring(item.name) .. "|" .. tostring(item.direction) .. "|" .. mx .. "," .. my
    local candidate = by_pair_key[wanted]
    if candidate and candidate.type == want_type then return candidate end
    return nil
  end
  -- Readback lookup for pair validation: an end may be a ghost OR an already
  -- BUILT entity (bots build between runs -- 2026-12-26 live: pair endpoints
  -- reported 'pair rollback: mate readback mismatch' because only ghosts were
  -- looked for). Rollback must only ever destroy ghosts CREATED by this call.
  local function _existing_at(item)
    local ok, found = common.safe(function()
      return surface.find_entities_filtered({ position = item.position, radius = 1.5 })
    end)
    for _, e in ipairs(ok and found or {}) do
      if e.position and same_tile(e.position, item.position) and direction_matches(item, e) then
        if e.name == item.name and end_type_matches(item, e) then return e end
        if e.name == "entity-ghost" then
          local okg, inner = common.safe(function() return e.ghost_name end)
          if okg and inner == item.name and end_type_matches(item, e) then return e end
        end
      end
    end
    return nil
  end
  -- Reciprocal neighbour check when the engine reports one (round-2 advisor:
  -- the old code assigned TWO values from safe_get which returns ONE, so the
  -- check was always bypassed).
  local function _pair_readback_ok(entry_item, mate_item)
    local ea, eb = _existing_at(entry_item), _existing_at(mate_item)
    if not ea or not eb then return false end
    local ok, nb = common.safe(function() return eb.underground_belt_neighbour end)
    if ok and nb and nb.position then
      return same_tile(nb.position, entry_item.position)
    end
    return true  -- ghost/endpoints cannot report neighbour yet; existence suffices
  end
  -- Intra-batch collision guard (round-2 advisor P1): independent can_place
  -- calls all see the CURRENT surface, so two new items claiming the same
  -- tile would both preview fine. Track claimed tiles for this batch.
  local claimed = {}
  local function _claim(item) claimed[_floor_tile(item)] = true end
  local function _claimed(item) return claimed[_floor_tile(item)] == true end
  for _, item in ipairs(params.items) do
    local skip = consumed[_key(item)] == true
    if not skip then
    if _claimed(item) then
      results[#results + 1] = {
        item = item, status = "failed", verified = false,
        error = "intra-batch conflict: tile already claimed by an earlier item",
      }
    elseif item.type ~= nil and item.type ~= "input" and item.type ~= "output" then
      results[#results + 1] = { item = item, status = "failed", verified = false, error = "bad type" }
    elseif item.type ~= nil and _partner_of(item) == nil then
      -- Unmatched typed end: reject before mutating anything.
      results[#results + 1] = {
        item = item, status = "failed", verified = false,
        error = "unmatched underground-belt end (partner not found at 2-tile offset)",
      }
    else
      local mate = _partner_of(item)
      if mate then
      consumed[_key(item)] = true
      consumed[_key(mate)] = true
      _claim(item)
      _claim(mate)
      local res_a = place_one(surface, force, item, dry_run)
      local res_b = place_one(surface, force, mate, dry_run)
      results[#results + 1] = res_a
      results[#results + 1] = res_b
      if not dry_run then
        local ok_a = res_a.status == "placed" or res_a.status == "exists"
        local ok_b = res_b.status == "placed" or res_b.status == "exists"
        if not (ok_a and ok_b and _pair_readback_ok(item, mate)) then
          -- only destroy ghosts THIS call created (status 'placed'); never
          -- touch pre-existing ghosts or built entities.
          for _, res in ipairs({ res_a, res_b }) do
            if res.status == "placed" then
              local g = _existing_at(res.item)
              if g and g.name == "entity-ghost" then common.safe(function() g.destroy() end) end
            end
          end
          res_a.status = "failed"
          res_a.error = "pair rollback: " .. tostring(res_a.error or res_b.error or "mate readback mismatch")
          res_a.verified = false
          res_b.status = "failed"
          res_b.error = "pair rollback"
          res_b.verified = false
        end
      end
      if res_a.status == "placed" or res_a.status == "preview" then
        materials[item.name] = (materials[item.name] or 0) + 1
      end
      if res_b.status == "placed" or res_b.status == "preview" then
        materials[mate.name] = (materials[mate.name] or 0) + 1
      end
      else
        _claim(item)
        local result = place_one(surface, force, item, dry_run)
        results[#results + 1] = result
        if result.status == "placed" or result.status == "preview" then
          materials[item.name] = (materials[item.name] or 0) + 1
        end
      end
    end
    end
  end
  local summary = { placed = 0, preview = 0, exists = 0, blocked = 0, failed = 0 }
  for _, result in ipairs(results) do summary[result.status] = (summary[result.status] or 0) + 1 end
  return {
    meta = { surface = surface.name, tick = game.tick, dry_run = dry_run },
    results = results,
    materials = materials,
    summary = summary,
  }
end

function M.register(dispatch)
  dispatch.register("place_ghost_checked", M.place_ghost_checked)
  dispatch.register("build_plan_ghosts", M.build_plan_ghosts)
end

return M

