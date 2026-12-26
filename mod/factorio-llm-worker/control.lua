-- factorio-llm-worker game side. One remote interface, one dispatch table.
local dispatch = require("scripts.dispatch")
local _common = require("scripts.common")  -- shared helpers; handlers use it from Phase 1b
require("scripts.handlers.perception").register(dispatch)
require("scripts.handlers.placement").register(dispatch)
require("scripts.handlers.deconstruct").register(dispatch)
require("scripts.handlers.rails").register(dispatch)
require("scripts.handlers.station").register(dispatch)

local PROTOCOL_VERSION = 1

dispatch.register("ping", function()
  return {
    protocol_version = PROTOCOL_VERSION,
    mod_version = script.active_mods["factorio-llm-worker"],
    factorio_version = script.active_mods["base"],
    space_age = script.active_mods["space-age"] ~= nil,
    tick = game.tick,
  }
end)

remote.add_interface("factorio_llm_worker", {
  rpc = function(method, params_json)
    dispatch.dispatch(method, params_json)
  end,
})
