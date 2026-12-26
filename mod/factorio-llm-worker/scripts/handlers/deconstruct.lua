-- Deconstruct handler: controlled removal of planner-placed ghosts/entities.
-- Purpose: clean up broken placements (e.g. mis-paired underground belts)
-- before replanning. Explicit targets only -- never blanket destruction.
-- Modes:
--   items: list of {name, position={x,y}} -> exact tile + name match
--   area + names: sweep entities/ghosts with those names inside the area
-- dry_run defaults to true (preview); per-call cap bounds accidents.
local common = require("scripts.common")

local M = {}

local MAX_REMOVALS = 4000

-- Real Factorio reports placed entities at requested +0.5 (pitfall P);
-- floor() matching identifies the tile unambiguously.
local function same_tile(a, b)
  return math.floor(a.x) == math.floor(b.x) and math.floor(a.y) == math.floor(b.y)
end

local function match_name(e, name)
  if e.name == name then return true end
  if e.name == "entity-ghost" then
    local ok, inner = common.safe(function() return e.ghost_name end)
    if ok and inner == name then return true end
  end
  return false
end

-- Round-2 advisor P0: removal identity must match placement identity as
-- closely as the manifest allows. When the target specifies direction or a
-- belt end type, require it -- a same-name, same-tile entity facing another
-- way (or with the wrong end type) must NOT be removed.
local function match_direction(item, e)
  if item.direction == nil then return true end
  if e.direction == nil then return true end
  return e.direction == item.direction
end

local function match_end_type(item, e)
  if item.type == nil then return true end
  local ok, bt = common.safe(function() return e.belt_to_ground_type end)
  if not ok or bt == nil then return true end  -- ghosts may not expose it
  return bt == item.type
end

local function entity_name(e)
  if e.name == "entity-ghost" then
    local ok, inner = common.safe(function() return e.ghost_name end)
    if ok and inner then return inner end
  end
  return e.name
end

local function collect(surface, params)
  local targets = {}
  if type(params.items) == "table" and #params.items > 0 then
    for _, item in ipairs(params.items) do
      if type(item) ~= "table" or type(item.name) ~= "string"
        or type(item.position) ~= "table"
        or type(item.position.x) ~= "number" or type(item.position.y) ~= "number" then
        error("items need {name, position={x,y}}")
      end
      -- carry direction/type through so removal identity matches the
      -- manifest's canonical identity (round-2 advisor P0).
      local target = { name = item.name, position = item.position }
      if type(item.direction) == "number" then target.direction = item.direction end
      if type(item.type) == "string" then target.type = item.type end
      targets[#targets + 1] = target
    end
  elseif type(params.area) == "table" and type(params.names) == "table" and #params.names > 0 then
    local area, err = common.normalize_area(params.area)
    if not area then error(err) end
    -- find_entities_filtered's name filter matches the OUTER name only: an
    -- entity-ghost never matches 'express-underground-belt' (codex review
    -- 2026-12-26). Scan with entity-ghost included and post-filter by inner
    -- name, then dedupe so dry-run and apply see the same manifest.
    local want = {}
    for _, n in ipairs(params.names) do want[n] = true end
    local scan_names = {}
    for n in pairs(want) do scan_names[#scan_names + 1] = n end
    scan_names[#scan_names + 1] = "entity-ghost"
    local ok, found = common.safe(function()
      return surface.find_entities_filtered({ area = area, name = scan_names })
    end)
    if not ok then error(tostring(found)) end
    local seen = {}
    for _, e in ipairs(found or {}) do
      local inner = e.name
      if e.name == "entity-ghost" then
        local okg, g = common.safe(function() return e.ghost_name end)
        inner = okg and g or nil
      end
      if inner and want[inner] then
        local key = (inner or "?") .. "@" .. math.floor(e.position.x) .. "," .. math.floor(e.position.y)
        if not seen[key] then
          seen[key] = true
          targets[#targets + 1] = { entity = e }
        end
      end
    end
  else
    error("need items={...} or area=... names={...}")
  end
  if #targets > MAX_REMOVALS then
    error("removal cap exceeded: " .. #targets .. " > " .. MAX_REMOVALS)
  end
  return targets
end

function M.remove_items(params)
  local surface, err = common.resolve_surface(params and params.surface)
  if not surface then error(err) end
  local dry_run = params and params.dry_run ~= false
  local targets = collect(surface, params or {})
  local removed, skipped = 0, 0
  local failed = 0
  local by_name = {}
  for _, t in ipairs(targets) do
    local e = t.entity
    if not e and t.position then
      local ok, found = common.safe(function()
        return surface.find_entities_filtered({ position = t.position, radius = 1.5 })
      end)
      for _, cand in ipairs(ok and found or {}) do
        if cand.position and same_tile(cand.position, t.position) and match_name(cand, t.name)
          and match_direction(t, cand) and match_end_type(t, cand) then
          e = cand
          break
        end
      end
    end
    if not e then
      skipped = skipped + 1
    elseif dry_run then
      removed = removed + 1
      local nm = entity_name(e)
      by_name[nm] = (by_name[nm] or 0) + 1
    else
      -- read the name BEFORE destroy: destroyed entities are invalid in Lua
      local nm = entity_name(e)
      local ok, res = common.safe(function() return e.destroy() end)
      if ok and res then
        removed = removed + 1
        by_name[nm] = (by_name[nm] or 0) + 1
      else
        failed = failed + 1
      end
    end
  end
  -- skipped = target not found (already absent); failed = found but destroy
  -- refused. Round-2 advisor: these must be distinguishable so a cutover can
  -- tell "nothing to do" from "removal broke".
  return { dry_run = dry_run, removed = removed, skipped = skipped, failed = failed, by_name = by_name }
end

function M.register(dispatch)
  dispatch.register("remove_items", M.remove_items)
end

return M
