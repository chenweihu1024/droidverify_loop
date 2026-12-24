import io
import json
from pathlib import Path

from dvl.mcp_server import McpApp, encode_framed_message, handle_rpc, read_framed_message


def test_encode_uses_content_length_and_crlf():
    framed = encode_framed_message({"jsonrpc": "2.0", "id": 1, "result": {"ok": True}})
    assert framed.startswith(b"Content-Length: ")
    header, body = framed.split(b"\r\n\r\n", 1)
    length = int(header.decode("ascii").split(":")[1].strip())
    assert length == len(body)
    assert json.loads(body)["result"]["ok"] is True


def test_read_framed_initialize_roundtrip():
    request = {"jsonrpc": "2.0", "id": 7, "method": "initialize", "params": {}}
    stream = io.BytesIO(encode_framed_message(request))
    parsed = read_framed_message(stream)
    assert parsed["method"] == "initialize"
    assert parsed["id"] == 7


def test_newline_json_is_not_a_valid_mcp_frame():
    stream = io.BytesIO(b'{"jsonrpc":"2.0","id":1,"method":"ping"}\n')
    try:
        read_framed_message(stream)
        raised = False
    except ValueError:
        raised = True
    assert raised is True


def test_handle_rpc_lists_dvl_verify_as_closing_tool(tmp_path: Path):
    app = McpApp(tmp_path)
    resp = handle_rpc(app, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    tools = {t["name"]: t for t in resp["result"]["tools"]}
    assert "dvl_verify" in tools
    assert "收尾" in tools["dvl_verify"]["description"]
