"""Reviewable branches of proposed diagram changes ("changesets").

Flow: an agent (or human) opens a branch on a diagram and adds items. A human
approves or rejects each item. Merging applies the approved items to the real
diagram, in order, through the same router functions the REST API uses (so
RBAC, risk scoring, audit and notifications behave as for a normal edit), and
snapshots one DiagramVersion for the whole merge.

Item ops and their payloads:
  upsert_node      {node: <React Flow node>}
  delete_node      {node_id}
  upsert_edge      {edge: <React Flow edge>}
  delete_edge      {edge_id}
  add_model        {framework_id, name, description?}
  add_threat       {model_id | model_item_id, threat_id, element_id, element_type, likelihood?, impact?, comments?}
  update_threat    {diagram_threat_id, status?, comments?, likelihood?, impact?,
                    residual_likelihood?, residual_impact?, residual_comments?}
  remove_threat    {diagram_threat_id}
  add_mitigation   {model_id | model_item_id, mitigation_id, element_id, element_type,
                    threat_id? | threat_item_id?, status?, comments?}
  add_custom_threat     {framework_id, name, description?, category?, + add_threat fields minus threat_id}
                        creates a custom catalog threat on merge, then attaches it
  add_custom_mitigation {framework_id, name, description?, category?, + add_mitigation fields minus mitigation_id}
  update_mitigation {diagram_mitigation_id, status?, comments?}
  remove_mitigation {diagram_mitigation_id}

`*_item_id` lets an item reference something created by an earlier item of
the same branch (a model, or a threat a mitigation addresses); it resolves to
the real id at merge time.
"""

from copy import deepcopy
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException
from sqlalchemy.orm import Session, object_session

from app.models import ChangeSet, ChangeSetItem, Diagram, DiagramMitigation, DiagramThreat, User
from app.services.audit import log_event
from app.services.version_service import VersionService

GRAPH_OPS = {"upsert_node", "delete_node", "upsert_edge", "delete_edge"}
OPS = GRAPH_OPS | {
    "add_model",
    "add_threat",
    "update_threat",
    "remove_threat",
    "add_mitigation",
    "update_mitigation",
    "remove_mitigation",
    "add_custom_threat",
    "add_custom_mitigation",
}

_REQUIRED = {
    "upsert_node": ("node",),
    "delete_node": ("node_id",),
    "upsert_edge": ("edge",),
    "delete_edge": ("edge_id",),
    "add_model": ("framework_id", "name"),
    "add_threat": ("threat_id", "element_id", "element_type"),
    "update_threat": ("diagram_threat_id",),
    "remove_threat": ("diagram_threat_id",),
    "add_mitigation": ("mitigation_id", "element_id", "element_type"),
    "update_mitigation": ("diagram_mitigation_id",),
    "remove_mitigation": ("diagram_mitigation_id",),
    "add_custom_threat": ("framework_id", "name", "element_id", "element_type"),
    "add_custom_mitigation": ("framework_id", "name", "element_id", "element_type"),
}


class ChangeSetError(ValueError):
    pass


def validate_item(op: str, payload: dict[str, Any]) -> None:
    if op not in OPS:
        raise ChangeSetError(f"Unknown op '{op}'. Valid: {', '.join(sorted(OPS))}")
    if not isinstance(payload, dict):
        raise ChangeSetError("payload must be an object")
    missing = [k for k in _REQUIRED[op] if payload.get(k) in (None, "")]
    if missing:
        raise ChangeSetError(f"{op}: missing {', '.join(missing)}")
    if op in ("add_threat", "add_mitigation", "add_custom_threat", "add_custom_mitigation") and payload.get("model_id") is None and payload.get("model_item_id") is None:
        raise ChangeSetError(f"{op}: set model_id or model_item_id")
    if op == "upsert_node":
        node = payload["node"]
        if not isinstance(node, dict) or not node.get("id"):
            raise ChangeSetError("upsert_node: node.id is required")
    if op == "upsert_edge":
        edge = payload["edge"]
        if not isinstance(edge, dict) or not all(edge.get(k) for k in ("id", "source", "target")):
            raise ChangeSetError("upsert_edge: edge.id, edge.source and edge.target are required")


# ── Graph helpers ────────────────────────────────────────────────────────────

def _graph(data: dict | None) -> dict:
    data = deepcopy(data) if data else {}
    data.setdefault("nodes", [])
    data.setdefault("edges", [])
    return data


def apply_graph_op(data: dict, op: str, payload: dict) -> dict:
    """Apply one graph op to a React Flow graph in place and return it."""
    if op == "upsert_node":
        node = payload["node"]
        data["nodes"] = [n for n in data["nodes"] if n.get("id") != node["id"]] + [node]
    elif op == "delete_node":
        nid = payload["node_id"]
        data["nodes"] = [n for n in data["nodes"] if n.get("id") != nid]
        data["edges"] = [e for e in data["edges"] if e.get("source") != nid and e.get("target") != nid]
    elif op == "upsert_edge":
        edge = payload["edge"]
        data["edges"] = [e for e in data["edges"] if e.get("id") != edge["id"]] + [edge]
    elif op == "delete_edge":
        data["edges"] = [e for e in data["edges"] if e.get("id") != payload["edge_id"]]
    return data


def _element_id(item: ChangeSetItem) -> str | None:
    p = item.payload or {}
    if item.op == "upsert_node":
        return p["node"].get("id")
    if item.op == "upsert_edge":
        return p["edge"].get("id")
    return p.get("node_id") or p.get("edge_id")


# React Flow display state that the canvas saves along with each element.
_VIEW_STATE = {"measured", "selected", "dragging", "resizing", "zIndex"}


def same_element(a: dict | None, b: dict | None) -> bool:
    """Whether two versions of a node or edge are the same to a person."""
    def content(e: dict | None) -> dict | None:
        return e and {k: v for k, v in e.items() if k not in _VIEW_STATE}

    return content(a) == content(b)


def _elements(data: dict | None) -> dict[str, Any]:
    g = _graph(data)
    return {e.get("id"): e for e in g["nodes"] + g["edges"]}


def preview_graph(cs: ChangeSet, statuses: tuple[str, ...] = ("pending", "approved")) -> dict:
    """Main's current graph with this branch's graph items applied (for the canvas preview)."""
    data = _graph(cs.diagram.diagram_data)
    for item in cs.items:
        if item.op in GRAPH_OPS and item.status in statuses:
            apply_graph_op(data, item.op, item.payload)
    return data


def conflicts(cs: ChangeSet) -> list[dict]:
    """Elements this branch touches that also changed on main since the branch was cut."""
    if cs.base_data is None:
        return []
    base, main = _elements(cs.base_data), _elements(cs.diagram.diagram_data)
    out, seen = [], set()
    for item in cs.items:
        if item.op not in GRAPH_OPS or item.status in ("rejected", "applied"):
            continue
        eid = _element_id(item)
        if eid in seen:
            continue
        if not same_element(base.get(eid), main.get(eid)):
            seen.add(eid)
            out.append({"element_id": eid, "item_id": item.id, "base": base.get(eid), "main": main.get(eid)})
    return out


def _rebase(base: dict | None, before: dict, after: dict) -> dict:
    """Move `base` forward by what one merge changed, and nothing else.

    Other people's edits must keep showing up as conflicts for the items that
    are still open, so the base can't simply become the current graph.
    """
    out = _graph(base)
    for kind in ("nodes", "edges"):
        old, new = ({e.get("id"): e for e in g[kind]} for g in (before, after))
        cur = {e.get("id"): e for e in out[kind]}
        for eid in old.keys() | new.keys():
            if old.get(eid) != new.get(eid):
                cur.pop(eid, None)
                if eid in new:
                    cur[eid] = deepcopy(new[eid])
        out[kind] = list(cur.values())
    return out


def attached_counts(db: Session, diagram_id: int, element_ids: set[str]) -> dict[str, int]:
    """How many threats and mitigations sit on these elements."""
    return {
        name: db.query(m).filter(m.diagram_id == diagram_id, m.element_id.in_(element_ids)).count()
        for name, m in (("threats", DiagramThreat), ("mitigations", DiagramMitigation))
    }


def _remove_attached(db: Session, diagram: Diagram, element_ids: set[str], user: User) -> None:
    """Delete the threats and mitigations of elements that left the diagram."""
    from app.routers import diagram_mitigations as dm_router
    from app.routers import diagram_threats as dt_router

    def ids(model):
        return [i for (i,) in db.query(model.id).filter(model.diagram_id == diagram.id, model.element_id.in_(element_ids))]

    for tid in ids(DiagramThreat):  # also deletes the mitigations linked to the threat
        dt_router.delete_diagram_threat(diagram_threat_id=tid, current_user=user, db=db)
    for mid in ids(DiagramMitigation):
        dm_router.delete_diagram_mitigation(diagram_mitigation_id=mid, current_user=user, db=db)


# ── Lifecycle ────────────────────────────────────────────────────────────────

def open_changeset(
    db: Session,
    diagram: Diagram,
    user: User,
    name: str,
    summary: str | None = None,
    agent_name: str | None = None,
    source_repo_url: str | None = None,
    source_commit: str | None = None,
) -> ChangeSet:
    cs = ChangeSet(
        diagram_id=diagram.id,
        name=name.strip()[:200] or "proposal",
        summary=summary,
        base_version=diagram.current_version or 0,
        base_data=deepcopy(diagram.diagram_data),
        author_id=user.id,
        agent_name=agent_name,
        source_repo_url=source_repo_url,
        source_commit=source_commit,
    )
    db.add(cs)
    db.flush()
    log_event(
        db,
        action="changeset_opened",
        entity_type="changeset",
        entity_name=cs.name,
        details={"changeset_id": cs.id, "agent": agent_name},
        product_id=diagram.product_id,
        diagram_id=diagram.id,
        user_id=user.id,
    )
    return cs


def add_items(db: Session, cs: ChangeSet, items: list[dict]) -> list[ChangeSetItem]:
    if cs.status != "open":
        raise ChangeSetError(f"Branch '{cs.name}' is {cs.status}; open a new one")
    created = []
    for raw in items:
        op, payload = raw.get("op"), raw.get("payload") or {}
        validate_item(op, payload)
        item = ChangeSetItem(
            changeset_id=cs.id,
            op=op,
            payload=payload,
            rationale=raw.get("rationale"),
            evidence=raw.get("evidence"),
        )
        db.add(item)
        created.append(item)
    db.flush()
    return created


def review_items(db: Session, cs: ChangeSet, user: User, item_ids: list[int] | None, decision: str, note: str | None) -> int:
    """Approve or reject pending items (all pending ones when item_ids is None)."""
    if decision not in ("approved", "rejected", "pending"):
        raise ChangeSetError("decision must be approved, rejected or pending")
    if cs.status != "open":
        raise ChangeSetError(f"Branch is {cs.status}")
    count = 0
    now = datetime.now(timezone.utc)
    for item in cs.items:
        if item_ids is not None and item.id not in item_ids:
            continue
        if item.status in ("applied",):
            continue
        if item_ids is None and item.status != "pending":
            continue
        item.status = decision
        item.error = None
        item.reviewer_id = user.id if decision != "pending" else None
        item.reviewed_at = now if decision != "pending" else None
        if note is not None:
            item.review_note = note
        count += 1
    log_event(
        db,
        action=f"changeset_items_{decision}",
        entity_type="changeset",
        entity_name=cs.name,
        details={"changeset_id": cs.id, "count": count, "item_ids": item_ids},
        product_id=cs.diagram.product_id,
        diagram_id=cs.diagram_id,
        user_id=user.id,
    )
    return count


def _http_msg(exc: HTTPException) -> str:
    return f"{exc.status_code}: {exc.detail}"


def merge(db: Session, cs: ChangeSet, user: User, resolutions: dict[str, str] | None = None) -> dict:
    """Apply approved items to the real diagram. Pending and failed items stay on the branch.

    The canvas is written first, so threats and mitigations are checked against
    the diagram they will actually sit on. Those left on a deleted element are
    removed with it.

    `resolutions` maps conflicting element_id -> "branch" | "main". Conflicts
    without a resolution block the merge.
    """
    from app.routers import diagram_mitigations as dm_router
    from app.routers import diagram_threats as dt_router
    from app.routers import mitigations as mitigations_router
    from app.routers import models as models_router
    from app.routers import threats as threats_router
    from app.schemas import DiagramMitigationCreate, DiagramMitigationUpdate, MitigationCreate, ThreatCreate
    from app.schemas.model import ModelCreate
    from app.schemas.threat import DiagramThreatCreate, DiagramThreatUpdate

    diagram = cs.diagram
    # Locked until the graph is written, so a canvas save can't slip in between.
    db.refresh(diagram, with_for_update=True)
    db.refresh(cs)
    if cs.status != "open":
        raise ChangeSetError(f"Branch is {cs.status}")
    approved = [i for i in cs.items if i.status == "approved"]
    if not approved:
        raise ChangeSetError("Nothing approved to merge")

    resolutions = resolutions or {}
    open_conflicts = {c["element_id"] for c in conflicts(cs)}
    unresolved = [eid for eid in open_conflicts if resolutions.get(eid) not in ("branch", "main")]
    approved_graph_ids = {_element_id(i) for i in approved if i.op in GRAPH_OPS}
    unresolved = [eid for eid in unresolved if eid in approved_graph_ids]
    if unresolved:
        raise ChangeSetError(f"Unresolved conflicts on: {', '.join(sorted(unresolved))}")

    before = _graph(diagram.diagram_data)
    data = _graph(diagram.diagram_data)
    # item id -> created model/threat/mitigation id, including earlier merges of this branch
    created: dict[int, int] = {i.id: i.result_id for i in cs.items if i.status == "applied" and i.result_id is not None}
    applied = failed = 0

    def ref(p: dict, key: str, item_key: str) -> int | None:
        if p.get(key) is not None:
            return p[key]
        if p.get(item_key) is not None:
            rid = created.get(p[item_key])
            if rid is None:
                raise ChangeSetError(f"{item_key}={p[item_key]} was not applied")
            return rid
        return None

    graph_written = False
    for item in sorted(approved, key=lambda i: i.op not in GRAPH_OPS):  # stable: graph items first
        p = item.payload
        if item.op not in GRAPH_OPS and not graph_written:
            if data != before:
                diagram.diagram_data = deepcopy(data)
            graph_written = True
        try:
            if p.get("element_id") and p["element_id"] not in _elements(data):
                raise ChangeSetError(f"element {p['element_id']} is not on the diagram")
            if item.op in GRAPH_OPS:
                eid = _element_id(item)
                if eid in open_conflicts and resolutions.get(eid) == "main":
                    item.status, item.review_note = "rejected", (item.review_note or "") + " [kept main on merge]"
                    continue
                if item.op == "upsert_edge":
                    ids = {n.get("id") for n in data["nodes"]}
                    missing = [k for k in ("source", "target") if p["edge"][k] not in ids]
                    if missing:
                        raise ChangeSetError(f"edge {p['edge']['id']} points at a node that is not on the diagram ({', '.join(p['edge'][k] for k in missing)})")
                apply_graph_op(data, item.op, p)
                result_id = None
            elif item.op == "add_model":
                m = models_router.create_model(
                    model_data=ModelCreate(diagram_id=diagram.id, framework_id=p["framework_id"], name=p["name"], description=p.get("description")),
                    current_user=user, db=db,
                )
                result_id = m["id"] if isinstance(m, dict) else m.id
            elif item.op in ("add_custom_threat", "add_custom_mitigation"):
                kb_fields = dict(framework_id=p["framework_id"], name=p["name"], description=p.get("description"), category=p.get("category"))
                if item.op == "add_custom_threat":
                    kb = threats_router.create_threat(threat=ThreatCreate(**kb_fields), current_user=user, db=db)
                    dt = dt_router.create_diagram_threat(
                        diagram_threat=DiagramThreatCreate(
                            diagram_id=diagram.id, model_id=ref(p, "model_id", "model_item_id"), threat_id=kb.id,
                            element_id=p["element_id"], element_type=p["element_type"],
                            likelihood=p.get("likelihood"), impact=p.get("impact"), comments=p.get("comments") or item.rationale,
                        ),
                        current_user=user, db=db,
                    )
                    result_id = dt.id
                else:
                    kb = mitigations_router.create_mitigation(mitigation=MitigationCreate(**kb_fields), current_user=user, db=db)
                    dm = dm_router.create_diagram_mitigation(
                        diagram_mitigation=DiagramMitigationCreate(
                            diagram_id=diagram.id, model_id=ref(p, "model_id", "model_item_id"), mitigation_id=kb.id,
                            element_id=p["element_id"], element_type=p["element_type"],
                            threat_id=ref(p, "threat_id", "threat_item_id"), status=p.get("status") or "proposed",
                            comments=p.get("comments") or item.rationale,
                        ),
                        current_user=user, db=db,
                    )
                    result_id = dm.id
            elif item.op == "add_threat":
                dt = dt_router.create_diagram_threat(
                    diagram_threat=DiagramThreatCreate(
                        diagram_id=diagram.id,
                        model_id=ref(p, "model_id", "model_item_id"),
                        threat_id=p["threat_id"],
                        element_id=p["element_id"],
                        element_type=p["element_type"],
                        likelihood=p.get("likelihood"),
                        impact=p.get("impact"),
                        comments=p.get("comments") or item.rationale,
                    ),
                    current_user=user, db=db,
                )
                result_id = dt.id
            elif item.op == "update_threat":
                fields = {k: p[k] for k in ("status", "comments", "likelihood", "impact", "residual_likelihood", "residual_impact", "residual_comments") if p.get(k) is not None}
                dt_router.update_diagram_threat(diagram_threat_id=p["diagram_threat_id"], diagram_threat=DiagramThreatUpdate(**fields), current_user=user, db=db)
                result_id = p["diagram_threat_id"]
            elif item.op == "remove_threat":
                dt_router.delete_diagram_threat(diagram_threat_id=p["diagram_threat_id"], current_user=user, db=db)
                result_id = p["diagram_threat_id"]
            elif item.op == "add_mitigation":
                dm = dm_router.create_diagram_mitigation(
                    diagram_mitigation=DiagramMitigationCreate(
                        diagram_id=diagram.id,
                        model_id=ref(p, "model_id", "model_item_id"),
                        mitigation_id=p["mitigation_id"],
                        element_id=p["element_id"],
                        element_type=p["element_type"],
                        threat_id=ref(p, "threat_id", "threat_item_id"),
                        status=p.get("status") or "proposed",
                        comments=p.get("comments") or item.rationale,
                    ),
                    current_user=user, db=db,
                )
                result_id = dm.id
            elif item.op == "update_mitigation":
                fields = {k: p[k] for k in ("status", "comments") if p.get(k) is not None}
                dm_router.update_diagram_mitigation(diagram_mitigation_id=p["diagram_mitigation_id"], diagram_mitigation=DiagramMitigationUpdate(**fields), current_user=user, db=db)
                result_id = p["diagram_mitigation_id"]
            else:  # remove_mitigation
                dm_router.delete_diagram_mitigation(diagram_mitigation_id=p["diagram_mitigation_id"], current_user=user, db=db)
                result_id = p["diagram_mitigation_id"]
            item.status, item.result_id, item.error = "applied", result_id, None
            if result_id is not None:
                created[item.id] = result_id
            applied += 1
        except (HTTPException, ChangeSetError, ValueError) as exc:
            # Router calls commit their own work, so earlier items stay applied; record and keep going.
            item.status = "failed"
            item.error = _http_msg(exc) if isinstance(exc, HTTPException) else str(exc)
            failed += 1

    if not graph_written and data != before:
        diagram.diagram_data = deepcopy(data)
    db.flush()
    gone = _elements(before).keys() - _elements(data).keys()
    if gone:
        _remove_attached(db, diagram, gone, user)
    db.refresh(diagram)
    if applied:
        version = VersionService.create_version(
            db=db,
            diagram=diagram,
            comment=f"Merged '{cs.name}'" + (f" ({cs.agent_name})" if cs.agent_name else ""),
        )
        if cs.source_commit and cs.source_repo_url == diagram.source_repo_url:
            diagram.source_commit = cs.source_commit  # the reviewed model now reflects this commit
        cs.merged_by = user.id
        cs.merged_at = datetime.now(timezone.utc)
        cs.merged_version = version.version_number
        cs.base_version = version.version_number
        if cs.base_data is not None:
            cs.base_data = _rebase(cs.base_data, before, data)
    # Failed items keep the branch open: a reviewer can approve them again to
    # retry, or reject them.
    if not any(i.status in ("pending", "failed") for i in cs.items):
        cs.status = "merged" if cs.merged_version else "closed"  # closed: every item was resolved to main
    log_event(
        db,
        action="changeset_merged",
        entity_type="changeset",
        entity_name=cs.name,
        details={"changeset_id": cs.id, "applied": applied, "failed": failed, "version": diagram.current_version},
        product_id=diagram.product_id,
        diagram_id=diagram.id,
        user_id=user.id,
    )
    db.commit()
    return {"applied": applied, "failed": failed, "version": diagram.current_version, "status": cs.status}


def close(db: Session, cs: ChangeSet, user: User) -> None:
    if cs.status != "open":
        raise ChangeSetError(f"Branch is {cs.status}")
    cs.status = "closed"
    log_event(
        db,
        action="changeset_closed",
        entity_type="changeset",
        entity_name=cs.name,
        details={"changeset_id": cs.id},
        product_id=cs.diagram.product_id,
        diagram_id=cs.diagram_id,
        user_id=user.id,
    )


def serialize(cs: ChangeSet, with_items: bool = True) -> dict:
    counts: dict[str, int] = {}
    for i in cs.items:
        counts[i.status] = counts.get(i.status, 0) + 1
    out = {
        "id": cs.id,
        "diagram_id": cs.diagram_id,
        "name": cs.name,
        "summary": cs.summary,
        "status": cs.status,
        "base_version": cs.base_version,
        "author_id": cs.author_id,
        "author_name": (cs.author.full_name or cs.author.email) if cs.author else None,
        "agent_name": cs.agent_name,
        "source_repo_url": cs.source_repo_url,
        "source_commit": cs.source_commit,
        "merged_version": cs.merged_version,
        "merged_at": cs.merged_at.isoformat() if cs.merged_at else None,
        "created_at": cs.created_at.isoformat() if cs.created_at else None,
        "counts": counts,
    }
    if with_items:
        db = object_session(cs)

        def removes(i: ChangeSetItem) -> dict[str, int] | None:
            """What a reviewer also deletes by approving this item."""
            if cs.status != "open" or i.op not in ("delete_node", "delete_edge") or i.status == "applied":
                return None
            ids = {_element_id(i)}
            if i.op == "delete_node":
                nid = i.payload["node_id"]
                ids |= {e.get("id") for e in _graph(cs.diagram.diagram_data)["edges"] if nid in (e.get("source"), e.get("target"))}
            return attached_counts(db, cs.diagram_id, ids)

        out["items"] = [
            {
                "id": i.id,
                "op": i.op,
                "payload": i.payload,
                "rationale": i.rationale,
                "evidence": i.evidence,
                "status": i.status,
                "review_note": i.review_note,
                "reviewer_name": (i.reviewer.full_name or i.reviewer.email) if i.reviewer else None,
                "reviewed_at": i.reviewed_at.isoformat() if i.reviewed_at else None,
                "result_id": i.result_id,
                "error": i.error,
                "also_removes": removes(i),
            }
            for i in cs.items
        ]
        out["conflicts"] = conflicts(cs) if cs.status == "open" else []
    return out


# ── Built-in assistant proposals → review items ──────────────────────────────

def item_from_ai_proposal(p: dict, model_items: dict[str, int], threat_items: dict[str, int]) -> dict | None:
    """Map an in-app assistant proposal (AIMessage.proposals[...]) to a review item.

    `model_items`/`threat_items` map assistant proposal ids to item ids already
    filed in the same branch, so cross-references survive the move.
    """
    t = p.get("type")
    model_ref: dict = {}
    if p.get("model_id"):
        model_ref = {"model_id": p["model_id"]}
    elif p.get("pending_model_proposal_id") in model_items:
        model_ref = {"model_item_id": model_items[p["pending_model_proposal_id"]]}
    threat_ref: dict = {}
    if p.get("for_threat_proposal_id") in threat_items:
        threat_ref = {"threat_item_id": threat_items[p["for_threat_proposal_id"]]}
    elem = {"element_id": p.get("element_id"), "element_type": p.get("element_type") or "node"}
    rationale = p.get("reasoning")

    if t == "create_model":
        return {"op": "add_model", "payload": {"framework_id": p["framework_id"], "name": p.get("name") or "Model"}, "rationale": rationale}
    if t == "threat":
        return {"op": "add_threat", "rationale": rationale, "payload": {
            **model_ref, **elem, "threat_id": p["threat_id"], "likelihood": p.get("likelihood"), "impact": p.get("impact")}}
    if t == "mitigation":
        return {"op": "add_mitigation", "rationale": rationale, "payload": {**model_ref, **elem, **threat_ref, "mitigation_id": p["mitigation_id"]}}
    if t == "suggest_kb_threat":
        return {"op": "add_custom_threat", "rationale": rationale, "payload": {
            **model_ref, **elem, "framework_id": p.get("framework_id"), "name": p["name"], "description": p.get("description"),
            "category": p.get("category"), "likelihood": p.get("likelihood"), "impact": p.get("impact")}}
    if t == "suggest_kb_mitigation":
        return {"op": "add_custom_mitigation", "rationale": rationale, "payload": {
            **model_ref, **elem, **threat_ref, "framework_id": p.get("framework_id"), "name": p["name"],
            "description": p.get("description"), "category": p.get("category")}}
    if t == "update_risk":
        return {"op": "update_threat", "rationale": rationale, "payload": {
            "diagram_threat_id": p["diagram_threat_id"], "likelihood": p["likelihood"], "impact": p["impact"]}}
    if t == "remove_threat":
        return {"op": "remove_threat", "rationale": rationale, "payload": {"diagram_threat_id": p["diagram_item_id"]}}
    if t == "remove_mitigation":
        return {"op": "remove_mitigation", "rationale": rationale, "payload": {"diagram_mitigation_id": p["diagram_item_id"]}}
    return None


def file_ai_proposals(db: Session, diagram: Diagram, user: User, conversation_id: int, picks: list[tuple]) -> ChangeSet:
    """File assistant proposals (list of (message, proposal)) on the conversation's open branch.

    Marks each proposal `status="filed"` with its branch and item id. Models go
    first so threats/mitigations in the same batch can reference them.
    """
    name = f"AI assistant (chat #{conversation_id})"
    cs = (
        db.query(ChangeSet)
        .filter(ChangeSet.diagram_id == diagram.id, ChangeSet.status == "open", ChangeSet.name == name)
        .first()
    ) or open_changeset(db, diagram, user, name, agent_name="ThreatAtlas assistant")

    # Earlier filings in this conversation can be referenced too.
    model_items: dict[str, int] = {}
    threat_items: dict[str, int] = {}
    from app.models.ai import AIMessage

    for msg in db.query(AIMessage).filter(AIMessage.conversation_id == conversation_id).all():
        for p in msg.proposals or []:
            if p.get("changeset_item_id") and p.get("changeset_id") == cs.id:
                (model_items if p.get("type") == "create_model" else threat_items)[p["id"]] = p["changeset_item_id"]

    order = {"create_model": 0, "threat": 1, "suggest_kb_threat": 1}
    picks = sorted(picks, key=lambda mp: order.get(mp[1].get("type"), 2))
    filed: dict[int, dict[str, dict]] = {}
    for msg, p in picks:
        raw = item_from_ai_proposal(p, model_items, threat_items)
        if raw is None:
            continue
        [item] = add_items(db, cs, [raw])
        if p.get("type") == "create_model":
            model_items[p["id"]] = item.id
        elif p.get("type") in ("threat", "suggest_kb_threat"):
            threat_items[p["id"]] = item.id
        filed.setdefault(msg.id, {})[p["id"]] = {"status": "filed", "changeset_id": cs.id, "changeset_item_id": item.id}

    for msg, _ in picks:
        updates = filed.get(msg.id)
        if updates:
            msg.proposals = [{**p, **updates[p["id"]]} if p["id"] in updates else p for p in (msg.proposals or [])]
    db.flush()
    return cs
