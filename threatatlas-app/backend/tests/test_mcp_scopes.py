"""MCP permissions (read / propose / write) and the built-in assistant filing to review branches."""

from urllib.parse import parse_qs, urlparse

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models import ChangeSet, DiagramThreat
from app.models.ai import AIConversation, AIMessage
from tests.test_mcp_oauth import _authorize, _exchange_code, _login, _pkce_pair, _register_client
from tests.test_mcp_server import (
    _create_diagram,
    _create_framework,
    _create_model,
    _create_product,
    _create_threat,
    call_tool,
    tool_error_text,
    tool_value,
)


def _node(nid: str) -> dict:
    return {"id": nid, "type": "custom", "position": {"x": 0, "y": 0}, "data": {"label": nid, "type": "process"}}


def _oauth_token(client: TestClient, user, scopes: list[str]) -> dict:
    client.cookies.clear()
    reg = _register_client(client)
    verifier, challenge = _pkce_pair()
    req = _authorize(client, reg["client_id"], challenge)
    _login(client, req, user.email)
    resp = client.post("/oauth/consent", data={"req": req, "action": "approve", "scope": scopes}, follow_redirects=False)
    code = parse_qs(urlparse(resp.headers["location"]).query)["code"][0]
    tok = _exchange_code(client, reg["client_id"], code, verifier).json()
    return {"Authorization": f"Bearer {tok['access_token']}"}


def test_consent_page_offers_scopes(client: TestClient, standard_user):
    client.cookies.clear()
    reg = _register_client(client)
    _, challenge = _pkce_pair()
    req = _authorize(client, reg["client_id"], challenge)
    resp = client.post("/oauth/login", data={"req": req, "email": standard_user.email, "password": "testpass123"})
    assert "mcp:propose" in resp.text and "mcp:write" in resp.text


def test_read_only_grant_cannot_propose(client: TestClient, db: Session, standard_user):
    product = _create_product(db, standard_user, agent_write_mode="propose")
    diagram = _create_diagram(db, product)
    headers = _oauth_token(client, standard_user, [])  # nothing ticked: read only
    assert tool_value(call_tool(client, headers, "get_diagram", {"diagram_id": diagram.id}))["id"] == diagram.id
    err = tool_error_text(call_tool(client, headers, "propose_changes", {
        "diagram_id": diagram.id, "items": [{"op": "upsert_node", "payload": {"node": _node("a")}}]}))
    assert "mcp:propose" in err


def test_propose_grant_cannot_write_directly(client: TestClient, db: Session, standard_user):
    product = _create_product(db, standard_user, agent_write_mode="direct")
    diagram = _create_diagram(db, product)
    headers = _oauth_token(client, standard_user, ["mcp:propose"])
    # Proposing still works on a direct-mode product.
    out = tool_value(call_tool(client, headers, "propose_changes", {
        "diagram_id": diagram.id, "items": [{"op": "upsert_node", "payload": {"node": _node("a")}}]}))
    assert out["proposed"] is True
    # But a direct write is refused, and so is delete.
    err = tool_error_text(call_tool(client, headers, "update_diagram", {
        "diagram_id": diagram.id, "diagram_data": {"nodes": [_node("b")], "edges": []}}))
    assert "mcp:write" in err
    assert "mcp:write" in tool_error_text(call_tool(client, headers, "delete_diagram", {"diagram_id": diagram.id}))


def test_write_grant_writes_directly(client: TestClient, db: Session, standard_user):
    product = _create_product(db, standard_user, agent_write_mode="direct")
    diagram = _create_diagram(db, product)
    headers = _oauth_token(client, standard_user, ["mcp:propose", "mcp:write"])
    out = tool_value(call_tool(client, headers, "update_diagram", {
        "diagram_id": diagram.id, "diagram_data": {"nodes": [_node("b")], "edges": []}}))
    assert out["diagram_data"]["nodes"][0]["id"] == "b"


def test_api_token_defaults_to_read_and_propose(client: TestClient, db: Session, standard_user, user_headers):
    product = _create_product(db, standard_user, agent_write_mode="direct")
    diagram = _create_diagram(db, product)
    raw = client.post("/api/api-tokens", headers=user_headers, json={"name": "agent"}).json()
    assert raw["mcp_scopes"] == ["mcp:propose", "mcp:read"]
    headers = {"Authorization": f"Bearer {raw['token']}"}
    assert "mcp:write" in tool_error_text(call_tool(client, headers, "delete_diagram", {"diagram_id": diagram.id}))

    full = client.post("/api/api-tokens", headers=user_headers,
                       json={"name": "ci", "mcp_scopes": ["mcp:read", "mcp:propose", "mcp:write"]}).json()
    call_tool(client, {"Authorization": f"Bearer {full['token']}"}, "delete_diagram", {"diagram_id": diagram.id})


def test_legacy_jwt_keeps_full_access(client: TestClient, db: Session, standard_user, user_headers):
    product = _create_product(db, standard_user, agent_write_mode="direct")
    diagram = _create_diagram(db, product)
    call_tool(client, user_headers, "delete_diagram", {"diagram_id": diagram.id})


# ── Built-in assistant ───────────────────────────────────────────────────────

def _chat(db: Session, user, mode: str):
    product = _create_product(db, user, agent_write_mode=mode)
    diagram = _create_diagram(db, product)
    fw = _create_framework(db)
    model = _create_model(db, diagram, fw)
    threat = _create_threat(db, fw)
    conv = AIConversation(diagram_id=diagram.id, user_id=user.id)
    db.add(conv)
    db.flush()
    msg = AIMessage(conversation_id=conv.id, role="assistant", content="x", proposals=[
        {"id": "p1", "type": "threat", "status": "pending", "threat_id": threat.id, "model_id": model.id,
         "element_id": "api", "element_type": "process", "reasoning": "public endpoint"},
        {"id": "p2", "type": "suggest_kb_mitigation", "status": "pending", "framework_id": fw.id, "model_id": model.id,
         "name": "Rate limit", "element_id": "api", "element_type": "process", "for_threat_proposal_id": "p1"},
    ])
    db.add(msg)
    db.flush()
    return diagram, conv, msg


def test_assistant_approve_all_files_to_review_branch(client: TestClient, db: Session, standard_user, user_headers):
    diagram, conv, msg = _chat(db, standard_user, "propose")
    r = client.post(f"/api/ai-conversations/{conv.id}/approve-all", headers=user_headers)
    assert r.status_code == 200, r.text
    assert r.json()["type"] == "filed" and r.json()["filed"] == 2
    assert db.query(DiagramThreat).filter(DiagramThreat.diagram_id == diagram.id).count() == 0

    db.expire_all()
    assert {p["status"] for p in msg.proposals} == {"filed"}
    cs = db.query(ChangeSet).filter(ChangeSet.diagram_id == diagram.id).one()
    assert cs.agent_name == "ThreatAtlas assistant"
    ops = [i.op for i in cs.items]
    assert ops == ["add_threat", "add_custom_mitigation"]
    assert cs.items[1].payload["threat_item_id"] == cs.items[0].id

    diagram.diagram_data = {"nodes": [_node("api")], "edges": []}
    db.flush()
    # Human approves and merges: threat + new KB mitigation linked to it.
    base = f"/api/diagrams/{diagram.id}/changesets/{cs.id}"
    client.post(f"{base}/review", headers=user_headers, json={"decision": "approved"})
    r = client.post(f"{base}/merge", headers=user_headers, json={})
    assert r.json()["applied"] == 2, r.json()
    dt = db.query(DiagramThreat).filter(DiagramThreat.diagram_id == diagram.id).one()
    assert dt.diagram_mitigations and dt.diagram_mitigations[0].mitigation.name == "Rate limit"


def test_assistant_approve_is_direct_in_direct_mode(client: TestClient, db: Session, standard_user, user_headers):
    diagram, conv, msg = _chat(db, standard_user, "direct")
    r = client.post(f"/api/ai-conversations/{conv.id}/messages/{msg.id}/approve-proposal",
                    headers=user_headers, json={"proposal_id": "p1"})
    assert r.status_code == 200 and r.json()["type"] == "threat"
    assert db.query(ChangeSet).filter(ChangeSet.diagram_id == diagram.id).count() == 0
