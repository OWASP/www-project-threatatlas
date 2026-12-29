"""Settings → MCP: connection address, active sessions and the activity log."""

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.config import settings
from app.models.mcp_oauth import McpAccessToken, McpRefreshToken
from tests.test_mcp_oauth import _full_flow
from tests.test_mcp_server import _create_diagram, _create_product, call_tool, rpc_post

LIST_TOOLS = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}


def _sessions(client, headers, **params):
    resp = client.get("/api/mcp/sessions", headers=headers, params=params)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _activity(client, headers, **params):
    resp = client.get("/api/mcp/activity", headers=headers, params=params)
    assert resp.status_code == 200, resp.text
    return resp.json()


@pytest.fixture()
def oauth(client: TestClient, db: Session, standard_user):
    """A signed-in OAuth client: (client id, MCP headers, token response)."""
    tokens = _full_flow(client, standard_user)
    client_id = db.query(McpAccessToken).filter_by(subject=str(standard_user.id)).one().client_id
    return client_id, {"Authorization": f"Bearer {tokens['access_token']}"}, tokens


def test_config_uses_the_oauth_issuer_address(client, user_headers):
    endpoint = client.get("/api/mcp/config", headers=user_headers).json()["endpoint"]
    assert endpoint == f"{settings.backend_base_url.rstrip('/')}/mcp/"


def test_oauth_session_is_listed_logged_and_revoked(client, standard_user, user_headers, oauth):
    client_id, mcp_headers, tokens = oauth
    call_tool(client, mcp_headers, "list_products", {})

    [session] = _sessions(client, user_headers)
    assert (session["kind"], session["key"], session["client_name"]) == ("oauth", client_id, "Test MCP Client")
    assert session["signed_in_at"] and session["last_used_at"] and session["expires_at"]
    assert [e["action"] for e in _activity(client, user_headers)] == ["list_products", "signed_in"]

    url = f"/api/mcp/sessions/oauth/{client_id}"
    assert client.delete(url, headers=user_headers, params={"user_id": standard_user.id}).status_code == 204
    assert rpc_post(client, mcp_headers, LIST_TOOLS).status_code == 401
    refreshed = client.post("/token", data={
        "grant_type": "refresh_token", "refresh_token": tokens["refresh_token"], "client_id": client_id})
    assert refreshed.status_code == 400
    assert _sessions(client, user_headers) == []
    assert _activity(client, user_headers)[0]["action"] == "access_revoked"
    assert client.delete(url, headers=user_headers, params={"user_id": standard_user.id}).status_code == 404


def test_expired_access_is_not_an_active_session(client, db, user_headers, oauth):
    past = datetime.now(timezone.utc) - timedelta(minutes=1)
    db.query(McpAccessToken).update({"expires_at": past})
    assert len(_sessions(client, user_headers)) == 1  # the client can still refresh
    db.query(McpRefreshToken).update({"expires_at": past})
    assert _sessions(client, user_headers) == []


def test_api_token_is_listed_once_it_uses_mcp(client, standard_user, user_headers):
    created = client.post("/api/api-tokens", headers=user_headers, json={"name": "my agent"}).json()
    token_headers = {"Authorization": f"Bearer {created['token']}"}
    assert _sessions(client, user_headers) == []
    call_tool(client, token_headers, "list_products", {})
    [session] = _sessions(client, user_headers)
    assert (session["kind"], session["client_name"]) == ("token", "my agent")

    url = f"/api/mcp/sessions/token/{session['key']}"
    # A token can't cut off other clients, or hide itself.
    assert client.delete(url, headers=token_headers, params={"user_id": standard_user.id}).status_code == 403
    assert client.delete(url, headers=user_headers, params={"user_id": standard_user.id}).status_code == 204
    assert rpc_post(client, token_headers, LIST_TOOLS).status_code == 401


def test_only_admins_see_or_revoke_other_people(client, standard_user, user_headers, other_headers, admin_headers, oauth):
    client_id, mcp_headers, _ = oauth
    url, params = f"/api/mcp/sessions/oauth/{client_id}", {"user_id": standard_user.id}
    assert _sessions(client, other_headers) == [] and _activity(client, other_headers) == []
    for path in ("sessions", "activity"):
        assert client.get(f"/api/mcp/{path}", headers=other_headers, params={"everyone": True}).status_code == 403
    assert client.delete(url, headers=other_headers, params=params).status_code == 403
    assert rpc_post(client, mcp_headers, LIST_TOOLS).status_code == 200

    assert _sessions(client, admin_headers) == []
    assert len(_sessions(client, admin_headers, everyone=True)) == 1
    assert client.delete(url, headers=admin_headers, params=params).status_code == 204
    assert rpc_post(client, mcp_headers, LIST_TOOLS).status_code == 401


def test_log_keeps_failures_but_not_arguments_or_hidden_names(client, db, standard_user, other_user, user_headers):
    mine = _create_diagram(db, _create_product(db, standard_user), name="My diagram")
    hidden = _create_diagram(db, _create_product(db, other_user), name="Secret diagram")
    call_tool(client, user_headers, "get_diagram", {"diagram_id": mine.id})
    call_tool(client, user_headers, "get_diagram", {"diagram_id": hidden.id})
    call_tool(client, user_headers, "get_diagram", {"diagram_id": "private-value"})

    invalid, denied, ok = _activity(client, user_headers)
    assert (ok["status"], ok["target"], ok["client_name"]) == ("ok", "My diagram", "Browser session")
    assert (denied["status"], denied["target"]) == ("denied", f"Diagram {hidden.id}")
    assert (invalid["status"], invalid["error"]) == ("error", "Invalid arguments")
    assert "private-value" not in str([invalid, denied, ok])
    assert [e["id"] for e in _activity(client, user_headers, before_id=denied["id"])] == [ok["id"]]
