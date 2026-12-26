-- Single RPC entry point. Python calls remote.call("factorio_llm_worker", "rpc", method, params_json);
-- handlers return plain Lua values, dispatch wraps them in a JSON envelope
-- and prints it with rcon.print (the only way RCON replies carry data).
local M = {}
M.handlers = {}

function M.register(name, fn)
  M.handlers[name] = fn
end

local function respond(tbl)
  rcon.print(helpers.table_to_json(tbl))
end

function M.dispatch(method, params_json)
  local handler = M.handlers[method]
  if not handler then
    respond({ ok = false, error = "unknown method: " .. tostring(method) })
    return
  end
  local params = {}
  if params_json ~= nil and params_json ~= "" then
    local decoded = helpers.json_to_table(params_json)
    if type(decoded) ~= "table" then
      respond({ ok = false, error = "params must be a JSON object string" })
      return
    end
    params = decoded
  end
  local ok, result = pcall(handler, params)
  if ok then
    respond({ ok = true, data = result or {} })
  else
    respond({ ok = false, error = tostring(result) })
  end
end

return M
