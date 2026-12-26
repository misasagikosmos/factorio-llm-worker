import pytest
from mcp.server.mcpserver.exceptions import ToolError

from factorio_llm_worker.tools.common import check_protocol_data

GOOD = {"protocol_version": 1, "factorio_version": "2.1.28", "tick": 42}


def test_check_protocol_data_accepts_current():
    check_protocol_data(GOOD)


def test_check_protocol_data_rejects_old_protocol():
    with pytest.raises(ToolError, match="protocol_version"):
        check_protocol_data({**GOOD, "protocol_version": 0})


def test_check_protocol_data_rejects_wrong_factorio():
    with pytest.raises(ToolError, match="unsupported Factorio"):
        check_protocol_data({**GOOD, "factorio_version": "2.0.77"})


def test_check_protocol_data_rejects_non_dict():
    with pytest.raises(ToolError):
        check_protocol_data("nope")

