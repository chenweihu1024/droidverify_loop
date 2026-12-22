from dvl.mcp_server import McpApp
from pathlib import Path


def test_mcp_lists_core_tools(tmp_path: Path):
    app = McpApp(tmp_path)
    names = {t["name"] for t in app.tools()}
    assert "dvl_verify" in names
    assert "gradle_check_env_fault" in names
    assert "state_machine_check_circuit_breaker" in names


def test_mcp_env_fault_tool(tmp_path: Path):
    app = McpApp(tmp_path)
    result = app.call("gradle_check_env_fault", {"text": "Could not resolve foo"})
    assert result["blocked"] is True
