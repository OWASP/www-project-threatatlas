"""Agent writes become reviewable proposals; humans approve and merge them."""

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models import DiagramThreat
from tests.conftest import _create_user, make_auth_headers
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
from app.models.enums import UserRole


def _node(nid: str, label: str, x: float = 0) -> dict:
    return {"id": nid, "type": "custom", "position": {"x": x, "y": 0}, "data": {"label": label, "type": "process"}}


def _edge(eid: str, s: str, t: str) -> dict:
    return {"id": eid, "source": s, "target": t, "type": "custom", "sourceHandle": "source-right", "targetHandle": "target-left"}


def _setup(db: Session, owner):
    product = _create_product(db, owner, agent_write_mode="propose")
    diagram = _create_diagram(db, product)
    fw = _create_framework(db)
    model = _create_model(db, diagram, fw)
    threat = _create_threat(db, fw)
    return product, diagram, model, threat


def test_update_diagram_is_proposed_not_applied(client: TestClient, db: Session, admin_user, admin_headers):
    _, diagram, _, _ = _setup(db, admin_user)
    graph = {"nodes": [_node("a", "API"), _node("b", "DB", 300)], "edges": [_edge("e1", "a", "b")]}
    out = tool_value(call_tool(client, admin_headers, "update_diagram", {"diagram_id": diagram.id, "diagram_data": graph}))
    assert out["proposed"] is True and len(out["item_ids"]) == 3
    db.refresh(diagram)
    assert diagram.diagram_data == {"nodes": [], "edges": []}

    branch = tool_value(call_tool(client, admin_headers, "get_branch", {"diagram_id": diagram.id, "branch_id": out["branch_id"]}))
    assert {i["op"] for i in branch["items"]} == {"upsert_node", "upsert_edge"}
    assert all(i["status"] == "pending" for i in branch["items"])


def test_review_and_merge_applies_only_approved(client: TestClient, db: Session, admin_user, admin_headers):
    _, diagram, model, threat = _setup(db, admin_user)
    out = tool_value(call_tool(client, admin_headers, "propose_changes", {
        "diagram_id": diagram.id,
        "branch_name": "dfd: api",
        "items": [
            {"op": "upsert_node", "payload": {"node": _node("a", "API")}, "rationale": "entry point",
             "evidence": [{"path": "app/main.py", "line": 1}]},
            {"op": "upsert_node", "payload": {"node": _node("x", "Wrong")}},
            {"op": "add_threat", "payload": {"model_id": model.id, "threat_id": threat.id, "element_id": "a",
                                             "element_type": "process", "likelihood": 4, "impact": 5}},
        ],
    }))
    bid, (keep, drop, th) = out["branch_id"], out["item_ids"]
    base = f"/api/diagrams/{diagram.id}/changesets/{bid}"

    r = client.post(f"{base}/review", headers=admin_headers, json={"item_ids": [drop], "decision": "rejected", "note": "no such service"})
    assert r.status_code == 200
    r = client.post(f"{base}/review", headers=admin_headers, json={"item_ids": [keep, th], "decision": "approved"})
    assert r.json()["updated"] == 2

    r = client.post(f"{base}/merge", headers=admin_headers, json={})
    assert r.status_code == 200, r.text
    assert r.json()["applied"] == 2 and r.json()["status"] == "merged"

    db.expire_all()
    assert [n["id"] for n in diagram.diagram_data["nodes"]] == ["a"]
    dt = db.query(DiagramThreat).filter(DiagramThreat.diagram_id == diagram.id).one()
    assert dt.risk_score == 20

    # The agent sees the outcome and the reviewer's note.
    branch = tool_value(call_tool(client, admin_headers, "get_branch", {"diagram_id": diagram.id, "branch_id": bid}))
    by_id = {i["id"]: i for i in branch["items"]}
    assert by_id[drop]["status"] == "rejected" and by_id[drop]["review_note"] == "no such service"
    assert by_id[th]["status"] == "applied" and by_id[th]["result_id"] == dt.id
    assert diagram.current_version == branch["merged_version"]


def test_item_references_resolve_within_branch(client: TestClient, db: Session, admin_user, admin_headers):
    _, diagram, _, _ = _setup(db, admin_user)
    threat = _create_threat(db, _create_framework(db, "LINDDUN"), "Linking")
    out = tool_value(call_tool(client, admin_headers, "propose_changes", {
        "diagram_id": diagram.id,
        "items": [{"op": "add_model", "payload": {"framework_id": threat.framework_id, "name": "Privacy"}}],
    }))
    bid, model_item = out["branch_id"], out["item_ids"][0]
    tool_value(call_tool(client, admin_headers, "propose_changes", {
        "diagram_id": diagram.id, "branch_id": bid,
        "items": [{"op": "add_threat", "payload": {"model_item_id": model_item, "threat_id": threat.id,
                                                   "element_id": "a", "element_type": "process"}}],
    }))
    base = f"/api/diagrams/{diagram.id}/changesets/{bid}"
    client.post(f"{base}/review", headers=admin_headers, json={"decision": "approved"})
    r = client.post(f"{base}/merge", headers=admin_headers, json={})
    assert r.json()["applied"] == 2, r.json()


def test_conflict_blocks_merge_until_resolved(client: TestClient, db: Session, admin_user, admin_headers):
    _, diagram, _, _ = _setup(db, admin_user)
    out = tool_value(call_tool(client, admin_headers, "propose_changes", {
        "diagram_id": diagram.id, "items": [{"op": "upsert_node", "payload": {"node": _node("a", "From agent")}}],
    }))
    # A human edits the same node on main meanwhile.
    diagram.diagram_data = {"nodes": [_node("a", "From human")], "edges": []}
    db.flush()
    base = f"/api/diagrams/{diagram.id}/changesets/{out['branch_id']}"
    client.post(f"{base}/review", headers=admin_headers, json={"decision": "approved"})
    r = client.post(f"{base}/merge", headers=admin_headers, json={})
    assert r.status_code == 400 and "a" in r.json()["detail"]
    r = client.post(f"{base}/merge", headers=admin_headers, json={"resolutions": {"a": "main"}})
    assert r.status_code == 200
    db.expire_all()
    assert diagram.diagram_data["nodes"][0]["data"]["label"] == "From human"


def test_agent_cannot_approve_and_viewer_cannot_review(client: TestClient, db: Session, admin_user, admin_headers):
    _, diagram, _, _ = _setup(db, admin_user)
    out = tool_value(call_tool(client, admin_headers, "propose_changes", {
        "diagram_id": diagram.id, "items": [{"op": "upsert_node", "payload": {"node": _node("a", "API")}}],
    }))
    # No MCP tool approves or merges.
    from app.mcp.server import mcp
    import asyncio
    names = {t.name for t in asyncio.run(mcp.list_tools())}
    assert not any(n for n in names if "approve" in n or "merge" in n)

    outsider = _create_user(db, "viewer@example.com", role=UserRole.STANDARD.value)
    r = client.post(f"/api/diagrams/{diagram.id}/changesets/{out['branch_id']}/review",
                    headers=make_auth_headers(outsider), json={"decision": "approved"})
    assert r.status_code in (403, 404)


def test_invalid_item_is_rejected(client: TestClient, db: Session, admin_user, admin_headers):
    _, diagram, _, _ = _setup(db, admin_user)
    res = call_tool(client, admin_headers, "propose_changes", {
        "diagram_id": diagram.id, "items": [{"op": "add_threat", "payload": {"threat_id": 1}}],
    })
    assert "missing" in tool_error_text(res)


def test_link_source_tracks_staleness(client: TestClient, db: Session, admin_user, admin_headers):
    _, diagram, _, _ = _setup(db, admin_user)
    url = "https://github.com/acme/api"
    first = tool_value(call_tool(client, admin_headers, "link_source", {"diagram_id": diagram.id, "repo_url": url, "commit_sha": "aaa"}))
    assert first["stale"] is False
    later = tool_value(call_tool(client, admin_headers, "link_source", {"diagram_id": diagram.id, "repo_url": url, "commit_sha": "bbb"}))
    assert later["stale"] is True and later["source_commit"] == "aaa"


def test_threat_model_prompt_is_listed(client: TestClient, admin_headers):
    from tests.test_mcp_server import rpc_post

    r = rpc_post(client, admin_headers, {"jsonrpc": "2.0", "id": 1, "method": "prompts/list", "params": {}})
    assert "threat_model_repo" in {p["name"] for p in r.json()["result"]["prompts"]}


def test_api_token_cannot_review(client: TestClient, db: Session, admin_user, admin_headers):
    _, diagram, _, _ = _setup(db, admin_user)
    out = tool_value(call_tool(client, admin_headers, "propose_changes", {
        "diagram_id": diagram.id, "items": [{"op": "upsert_node", "payload": {"node": _node("a", "API")}}],
    }))
    raw = client.post("/api/api-tokens", headers=admin_headers, json={"name": "agent"}).json()
    token = raw.get("token") or raw.get("raw_token") or raw.get("plain_token")
    assert token and token.startswith("ta_"), raw
    r = client.post(f"/api/diagrams/{diagram.id}/changesets/{out['branch_id']}/review",
                    headers={"Authorization": f"Bearer {token}"}, json={"decision": "approved"})
    assert r.status_code == 403


def test_edge_to_rejected_node_fails_instead_of_dangling(client: TestClient, db: Session, admin_user, admin_headers):
    _, diagram, _, _ = _setup(db, admin_user)
    out = tool_value(call_tool(client, admin_headers, "propose_changes", {"diagram_id": diagram.id, "items": [
        {"op": "upsert_node", "payload": {"node": _node("a", "API")}},
        {"op": "upsert_node", "payload": {"node": _node("b", "DB", 300)}},
        {"op": "upsert_edge", "payload": {"edge": _edge("e1", "a", "b")}},
    ]}))
    a, b, e = out["item_ids"]
    base = f"/api/diagrams/{diagram.id}/changesets/{out['branch_id']}"
    client.post(f"{base}/review", headers=admin_headers, json={"item_ids": [b], "decision": "rejected"})
    client.post(f"{base}/review", headers=admin_headers, json={"item_ids": [a, e], "decision": "approved"})
    r = client.post(f"{base}/merge", headers=admin_headers, json={})
    assert r.json()["applied"] == 1 and r.json()["failed"] == 1
    db.expire_all()
    assert diagram.diagram_data["edges"] == []
