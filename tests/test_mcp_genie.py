import asyncio
import socket
import threading
import time

import pytest
import uvicorn

from tests.test_system import database, make_user  # noqa: F401


@pytest.fixture
def live_mcp(database, monkeypatch):
    import main
    from mcp.server.transport_security import TransportSecuritySettings

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}/mcp"
    main.mcp_http_app = main.mcp.streamable_http_app(
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=["127.0.0.1:*"],
            allowed_origins=["http://127.0.0.1:*"],
        )
    )
    main.app.router.routes[-1].app = main.MCPBearerMiddleware(main.mcp_http_app)
    server = uvicorn.Server(uvicorn.Config(main.app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    if not server.started:
        server.should_exit = True
        thread.join(2)
        pytest.fail("Local MCP test server did not start")
    monkeypatch.setenv("MCP_URL", url)
    yield url
    server.should_exit = True
    thread.join(5)


def test_genie_uses_authenticated_mcp_client_and_discovers_required_tools(live_mcp, database):
    from agent import GenieAgent
    from security import issue_token

    user_id = make_user(diet="veg", budget=1000)
    token = issue_token(user_id)
    genie = GenieAgent()
    genie.mcp_url = live_mcp

    async def run():
        return [event async for event in genie.stream(user_id, "mcp-test-session-001", "view my cart", token)]

    events = asyncio.run(run())
    tool_names = {event["data"].get("name") for event in events if event["event"] == "tool_result"}
    assert "get_profile" in tool_names
    assert "get_preferences" in tool_names
    assert "view_cart" in tool_names
    assert any(event["event"] == "reply" for event in events)


def test_missing_bearer_is_rejected_by_mcp_endpoint(live_mcp, database):
    import httpx

    response = httpx.post(live_mcp, json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert response.status_code == 401
