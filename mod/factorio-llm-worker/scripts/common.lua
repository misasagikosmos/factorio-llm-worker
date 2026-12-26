-- Shared game-side helpers. Pure functions first (unit-testable with lupa);
-- game-dependent helpers only touch the Factorio API when called.
-- Pitfall convergence: K (broad scan + name filter, never type filter),
-- E (per-step pcall), can_place double-check (ok and res == true).
local M = {}

function M.distance(x1, y1, x2, y2)
  local dx, dy = x2 - x1, y2 - y1
  return math.sqrt(dx * dx + dy * dy)
end

function M.pos_distance(a, b)
  return M.distance(a.x, a.y, b.x, b.y)
end

-- Normalize an area given as {left_top={x,y}, right_bottom={x,y}} (either
-- corner order). Returns nil + error message when malformed.
function M.normalize_area(area)
  if type(area) ~= "table" or type(area.left_top) ~= "table" or type(area.right_bottom) ~= "table" then
    return nil, "area needs left_top and right_bottom"
  end
  local x1, y1 = area.left_top.x, area.left_top.y
  local x2, y2 = area.right_bottom.x, area.right_bottom.y
  if type(x1) ~= "number" or type(y1) ~= "number" or type(x2) ~= "number" or type(y2) ~= "number" then
    return nil, "area coordinates must be numbers"
  end
  local left, right = math.min(x1, x2), math.max(x1, x2)
  local top, bottom = math.min(y1, y2), math.max(y1, y2)
  return {
    left_top = { x = left, y = top },
    right_bottom = { x = right, y = bottom },
    width = right - left,
    height = bottom - top,
  }
end

function M.bbox_of(points)
  if type(points) ~= "table" or #points == 0 then return nil end
  local left, right, top, bottom = math.huge, -math.huge, math.huge, -math.huge
  for _, p in ipairs(points) do
    left, right = math.min(left, p.x), math.max(right, p.x)
    top, bottom = math.min(top, p.y), math.max(bottom, p.y)
  end
  return {
    left_top = { x = left, y = top },
    right_bottom = { x = right, y = bottom },
    width = right - left,
    height = bottom - top,
  }
end

-- Integer tile of a world position: tile (floor(x), floor(y)). Entities sit
-- at .5 centres, so the tile containing a position is its floor.
function M.tile_of(x, y)
  return math.floor(x), math.floor(y)
end

-- Half-open tile bbox {x_min, y_min, x_max_exclusive, y_max_exclusive} of
-- positions. Prefer this over bbox_of for planning: width = x_max - x_min
-- counts tiles exactly, including negative coordinates.
function M.tile_bbox_of(points)
  if type(points) ~= "table" or #points == 0 then return nil end
  local x_min, x_max, y_min, y_max = math.huge, -math.huge, math.huge, -math.huge
  for _, p in ipairs(points) do
    local tx, ty = M.tile_of(p.x, p.y)
    x_min, x_max = math.min(x_min, tx), math.max(x_max, tx + 1)
    y_min, y_max = math.min(y_min, ty), math.max(y_max, ty + 1)
  end
  return { x_min = x_min, y_min = y_min, x_max = x_max, y_max = y_max,
           width = x_max - x_min, height = y_max - y_min }
end

-- Chunk (32x32 tiles) containing a tile position. Chunk coords are floor
-- division, so negative tiles map to negative chunks.
function M.chunk_of(x, y, size)
  size = size or 32
  return math.floor(x / size), math.floor(y / size)
end

-- Is the chunk (cx, cy) charted (explored) for the player force? Returns
-- true/false when the API answered, nil when force/surface/API unavailable
-- (unknown visibility must never be treated as charted).
function M.is_chunk_charted(force, surface, cx, cy)
  if not force or not surface then return nil end
  local ok, result = M.safe(function() return force.is_chunk_charted(surface, { x = cx, y = cy }) end)
  if not ok then return nil end
  if type(result) == "boolean" then return result end
  return nil
end

-- Chunks overlapped by a normalized area, as { {x=, y=}, ... } sorted.
function M.chunks_overlapping(area, size)
  size = size or 32
  local cx1, cy1 = M.chunk_of(area.left_top.x, area.left_top.y, size)
  local cx2, cy2 = M.chunk_of(area.right_bottom.x - 1e-9, area.right_bottom.y - 1e-9, size)
  local out = {}
  for cx = cx1, cx2 do
    for cy = cy1, cy2 do out[#out + 1] = { x = cx, y = cy } end
  end
  return out
end

-- Pitfall: can_place returns ok, res where ok alone is not enough.
function M.can_place_ok(ok, res)
  return ok == true and res == true
end

-- Run fn under pcall; returns true, result or false, error message.
function M.safe(fn, ...)
  local ok, result = pcall(fn, ...)
  if ok then return true, result end
  return false, tostring(result)
end

-- Broad-scan filter: keep entities whose .name is in names (array or set).
function M.filter_by_names(entities, names)
  local wanted = {}
  if type(names) == "table" then
    for k, v in pairs(names) do
      if type(k) == "number" then wanted[v] = true else wanted[k] = v or true end
    end
  end
  local out = {}
  for _, entity in ipairs(entities or {}) do
    if wanted[entity.name] then out[#out + 1] = entity end
  end
  return out
end

-- JSON-safe copy: drop functions/threads, cap depth, turn sparse tables
-- into arrays only when keys are consecutive integers starting at 1.
function M.sanitize(value, depth)
  depth = depth or 0
  if depth > 8 then return nil end
  local t = type(value)
  if t == "string" or t == "number" or t == "boolean" then return value end
  if t ~= "table" then return nil end
  local is_array, count = true, 0
  for k in pairs(value) do
    count = count + 1
    if type(k) ~= "number" or k < 1 or k ~= math.floor(k) then is_array = false end
  end
  if is_array and count > 0 then
    local out = {}
    for i = 1, count do out[i] = M.sanitize(value[i], depth + 1) end
    return out
  end
  local out = {}
  for k, v in pairs(value) do
    if type(k) == "string" then out[k] = M.sanitize(v, depth + 1) end
  end
  return out
end

-- Game-dependent helpers (only called from handlers).
function M.resolve_surface(name)
  name = name or "nauvis"
  local surface = game.surfaces[name]
  if not surface then return nil, "unknown surface: " .. tostring(name) end
  return surface
end

-- Broad scan by area only, then filter by name in Lua (pitfall K).
function M.scan_broad(surface, area, names)
  local normalized, err = M.normalize_area(area)
  if not normalized then return nil, err end
  local ok, found = M.safe(function()
    return surface.find_entities_filtered({ area = normalized })
  end)
  if not ok then return nil, found end
  return M.filter_by_names(found, names)
end

return M

