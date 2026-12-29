"""ThreatAtlas MCP tools — v1 read/write surface for AI coding assistants.

Each tool calls the same router function the REST API uses, passing the
(user, db) resolved by the auth middleware for this request in place of
FastAPI's Depends() markers. RBAC, audit logging, and notifications all fire
exactly as they do for a normal web request, correctly attributed to the
token's owning user.
"""

from typing import Any, Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from app.mcp.context import PROPOSE, READ, WRITE, get_mcp_actor
from app.mcp.server import mcp
from app.services import changeset_service as changeset_svc
from app.services.collab_events import publish
from app.routers import component_templates as component_templates_router
from app.routers import diagram_mitigations as diagram_mitigations_router
from app.routers import diagram_threats as diagram_threats_router
from app.routers import diagrams as diagrams_router
from app.routers import frameworks as frameworks_router
from app.routers import mitigations as mitigations_router
from app.routers import models as models_router
from app.routers import product_downloads as product_downloads_router
from app.routers import products as products_router
from app.routers import search as search_router
from app.routers import threats as threats_router
from app.routers.component_templates import ApplyTemplateRequest, ComponentTemplateCreate
from app.schemas import (
    Diagram,
    DiagramCreate,
    DiagramMitigation,
    DiagramMitigationCreate,
    DiagramMitigationUpdate,
    DiagramMitigationWithDetails,
    DiagramUpdate,
    Framework,
    FrameworkCreate,
    Mitigation,
    MitigationCreate,
    Product,
    ProductCreate,
    ProductUpdate,
    Threat,
    ThreatCreate,
)
from app.schemas.model import ModelCreate, ModelWithFramework
from app.schemas.threat import DiagramThreat, DiagramThreatCreate, DiagramThreatUpdate


DiagramNodeSubtype = Literal["process", "datastore", "external", "boundary"]
DiagramSourceHandle = Literal["source-top", "source-right", "source-bottom", "source-left"]
DiagramTargetHandle = Literal["target-top", "target-right", "target-bottom", "target-left"]


class MCPDiagramPosition(BaseModel):
    """React Flow coordinates for a diagram node."""

    x: float
    y: float


class MCPDiagramNodeData(BaseModel):
    """ThreatAtlas-specific data rendered by the custom diagram node."""

    label: str
    type: DiagramNodeSubtype = Field(
        description="Architecture subtype: process, datastore, external, or boundary.",
    )

    model_config = ConfigDict(extra="allow")


class MCPDiagramNode(BaseModel):
    """A React Flow node using ThreatAtlas's custom architecture renderer."""

    id: str
    type: Literal["custom"] = Field(
        default="custom",
        description='React Flow renderer type. Must be "custom"; put the architecture subtype in data.type.',
    )
    position: MCPDiagramPosition
    data: MCPDiagramNodeData

    model_config = ConfigDict(extra="allow")


class MCPDiagramEdge(BaseModel):
    """A connection between explicit handles on two architecture nodes."""

    id: str
    source: str
    target: str
    type: Literal["custom"] = Field(
        default="custom",
        description='React Flow edge renderer type. Must be "custom".',
    )
    source_handle: DiagramSourceHandle = Field(
        alias="sourceHandle",
        description=(
            "Handle on the source node. Choose the side facing the target: for example, "
            "use source-right when the target is to the right."
        ),
    )
    target_handle: DiagramTargetHandle = Field(
        alias="targetHandle",
        description=(
            "Handle on the target node. Choose the side facing the source: for example, "
            "pair source-right with target-left."
        ),
    )

    model_config = ConfigDict(extra="allow", populate_by_name=True)


class MCPDiagramData(BaseModel):
    """Complete React Flow graph accepted by the MCP diagram tools."""

    nodes: list[MCPDiagramNode] = Field(default_factory=list)
    edges: list[MCPDiagramEdge] = Field(
        default_factory=list,
        description=(
            "Connections between explicit node handles. Select opposing handles from the "
            "nodes' relative positions (right/left, left/right, bottom/top, or top/bottom), "
            "and distribute multiple connections across suitable sides to reduce crossings."
        ),
    )

    model_config = ConfigDict(extra="allow")


def _call(fn, *args, **kwargs) -> Any:
    """Call a router function directly, translating HTTP errors (including
    RBAC's PermissionDenied, itself an HTTPException) into ValueErrors so
    FastMCP surfaces a clean message instead of a raw Starlette exception."""
    try:
        return fn(*args, **kwargs)
    except HTTPException as exc:
        raise ValueError(f"{exc.status_code}: {exc.detail}") from exc


def _dump(schema: type, obj: Any) -> dict:
    return schema.model_validate(obj).model_dump(mode="json")


def _dump_list(schema: type, objs: list) -> list[dict]:
    return [_dump(schema, obj) for obj in objs]


def _partial(model_cls: type, **kwargs) -> Any:
    """Build a pydantic model passing only the non-None kwargs, so fields the
    caller didn't specify stay unset — routers use model_dump(exclude_unset=True)
    for partial updates, so an explicit None here would wrongly clear a field."""
    return model_cls(**{k: v for k, v in kwargs.items() if v is not None})


def _diagram_of(actor, model_cls, row_id: int):
    from app.models import DiagramMitigation as DMORM, DiagramThreat as DTORM

    orm = DTORM if model_cls == "threat" else DMORM
    row = actor.db.query(orm).filter(orm.id == row_id).first()
    if row is None:
        raise ValueError(f"404: diagram {model_cls} {row_id} not found")
    return _diagram_for_write(actor, row.diagram_id)


# ── Proposal routing ─────────────────────────────────────────────────────────
# Products default to agent_write_mode="propose": diagram, threat and
# mitigation writes from MCP become items on a reviewable branch instead of
# changing the diagram. A human approves and merges them in the web UI; MCP
# has no tool to approve or merge, so an agent can never land its own work.

def _diagram_for_write(actor, diagram_id: int):
    from app.models import Diagram as DiagramORM
    from app.routers.diagram_versions import check_diagram_edit

    return _call(check_diagram_edit, diagram_id, actor.user, actor.db)


def _proposes(diagram, actor=None) -> bool:
    """True when this write should become a proposal. A direct write also needs mcp:write."""
    if (diagram.product.agent_write_mode or "propose") != "direct":
        return True
    if actor is not None:
        actor.require(WRITE)
    return False


def _open_branch(actor, diagram, branch_id: int | None = None, branch_name: str | None = None):
    """Return the agent's branch: the given one, else its newest open one, else a new one."""
    from app.models import ChangeSet

    q = actor.db.query(ChangeSet).filter(ChangeSet.diagram_id == diagram.id, ChangeSet.status == "open")
    if branch_id is not None:
        cs = q.filter(ChangeSet.id == branch_id).first()
        if cs is None:
            raise ValueError(f"No open branch {branch_id} on diagram {diagram.id}")
        return cs
    cs = q.filter(ChangeSet.author_id == actor.user.id, ChangeSet.agent_name == actor.agent_name).order_by(ChangeSet.id.desc()).first()
    if cs is None:
        cs = changeset_svc.open_changeset(actor.db, diagram, actor.user, branch_name or f"{actor.agent_name} proposal", agent_name=actor.agent_name)
    return cs


def _propose(actor, diagram, items: list[dict], branch_id: int | None = None) -> dict:
    cs = _open_branch(actor, diagram, branch_id)
    try:
        created = changeset_svc.add_items(actor.db, cs, items)
    except changeset_svc.ChangeSetError as exc:
        actor.db.rollback()
        raise ValueError(str(exc)) from exc
    actor.db.commit()
    publish(diagram.id, {"type": "changeset_updated", "changeset_id": cs.id})
    return {
        "proposed": True,
        "branch_id": cs.id,
        "branch_name": cs.name,
        "item_ids": [i.id for i in created],
        "note": "Pending human review in ThreatAtlas. Poll get_branch for decisions; nothing is applied until a human merges.",
    }


def _graph_diff_items(old: dict | None, new: dict) -> list[dict]:
    """Turn a full-graph replacement into node/edge upsert/delete items."""
    old = old or {}
    items: list[dict] = []
    for kind, key in (("node", "nodes"), ("edge", "edges")):
        before = {e.get("id"): e for e in old.get(key, [])}
        after = {e.get("id"): e for e in new.get(key, [])}
        for eid, el in after.items():
            if not changeset_svc.same_element(before.get(eid), el):
                items.append({"op": f"upsert_{kind}", "payload": {kind: el}})
        for eid in before.keys() - after.keys():
            items.append({"op": f"delete_{kind}", "payload": {f"{kind}_id": eid}})
    # Deleting nodes after edges keeps the review list readable.
    return sorted(items, key=lambda i: i["op"] == "delete_node")


@mcp.tool()
def list_products() -> list[dict]:
    """List products visible to the authenticated user."""
    actor = get_mcp_actor(READ)
    products = _call(products_router.list_products, current_user=actor.user, db=actor.db)
    return _dump_list(Product, products)


@mcp.tool()
def get_product(product_id: int) -> dict:
    """Get a single product by ID."""
    actor = get_mcp_actor(READ)
    product = _call(products_router.get_product, product_id=product_id, current_user=actor.user, db=actor.db)
    return _dump(Product, product)


@mcp.tool()
def create_product(
    name: str,
    description: str | None = None,
    is_public: bool = False,
    status: str | None = None,
    repository_url: str | None = None,
    confluence_url: str | None = None,
    application_url: str | None = None,
    business_area: str | None = None,
    owner_name: str | None = None,
    owner_email: str | None = None,
    jira_project_key: str | None = None,
    reviewer: str | None = None,
    contributors: str | None = None,
) -> dict:
    """Create a new product to hold diagrams and threat models.

    `status` is one of design/development/testing/deployment/production."""
    actor = get_mcp_actor(WRITE)
    payload = ProductCreate(
        name=name,
        description=description,
        is_public=is_public,
        status=status,
        repository_url=repository_url,
        confluence_url=confluence_url,
        application_url=application_url,
        business_area=business_area,
        owner_name=owner_name,
        owner_email=owner_email,
        jira_project_key=jira_project_key,
        reviewer=reviewer,
        contributors=contributors,
    )
    created = _call(products_router.create_product, product=payload, current_user=actor.user, db=actor.db)
    return _dump(Product, created)


@mcp.tool()
def update_product(
    product_id: int,
    name: str | None = None,
    description: str | None = None,
    is_public: bool | None = None,
    status: str | None = None,
    repository_url: str | None = None,
    confluence_url: str | None = None,
    application_url: str | None = None,
    business_area: str | None = None,
    owner_name: str | None = None,
    owner_email: str | None = None,
    jira_project_key: str | None = None,
    reviewer: str | None = None,
    contributors: str | None = None,
) -> dict:
    """Update a product's metadata. Only the fields you pass are changed."""
    actor = get_mcp_actor(WRITE)
    payload = _partial(
        ProductUpdate,
        name=name,
        description=description,
        is_public=is_public,
        status=status,
        repository_url=repository_url,
        confluence_url=confluence_url,
        application_url=application_url,
        business_area=business_area,
        owner_name=owner_name,
        owner_email=owner_email,
        jira_project_key=jira_project_key,
        reviewer=reviewer,
        contributors=contributors,
    )
    updated = _call(
        products_router.update_product,
        product_id=product_id,
        product=payload,
        current_user=actor.user,
        db=actor.db,
    )
    return _dump(Product, updated)


@mcp.tool()
def delete_product(product_id: int) -> None:
    """Delete a product. Only the product owner or an admin can do this —
    collaborators cannot, even with owner-level collaborator access."""
    actor = get_mcp_actor(WRITE)
    _call(products_router.delete_product, product_id=product_id, current_user=actor.user, db=actor.db)


@mcp.tool()
def list_diagrams(product_id: int | None = None) -> list[dict]:
    """List diagrams, optionally filtered by product_id."""
    actor = get_mcp_actor(READ)
    diagrams = _call(
        diagrams_router.list_diagrams,
        current_user=actor.user,
        product_id=product_id,
        db=actor.db,
    )
    return _dump_list(Diagram, diagrams)


@mcp.tool()
def get_diagram(diagram_id: int) -> dict:
    """Get a single diagram by ID, including its full diagram_data (nodes/edges)."""
    actor = get_mcp_actor(READ)
    diagram = _call(
        diagrams_router.get_diagram,
        diagram_id=diagram_id,
        current_user=actor.user,
        db=actor.db,
    )
    return _dump(Diagram, diagram)


@mcp.tool()
def create_diagram(
    product_id: int,
    name: str,
    description: str | None = None,
    diagram_data: MCPDiagramData | None = None,
) -> dict:
    """Create a new diagram for a product.

    `diagram_data` is the complete React Flow graph. Every node uses the
    top-level renderer `type: "custom"` and must set `data.type` to exactly one
    of `process`, `datastore`, `external`, or `boundary`. Every edge must use
    `sourceHandle` and `targetHandle`; choose opposing sides based on node
    positions and distribute connections to keep the diagram readable. Pass
    the graph now or fill it in later via update_diagram."""
    actor = get_mcp_actor(WRITE)
    payload = DiagramCreate(
        product_id=product_id,
        name=name,
        description=description,
        diagram_data=diagram_data.model_dump(mode="json", by_alias=True) if diagram_data is not None else None,
    )
    created = _call(diagrams_router.create_diagram, diagram=payload, current_user=actor.user, db=actor.db)
    return _dump(Diagram, created)


@mcp.tool()
def update_diagram(
    diagram_id: int,
    name: str | None = None,
    description: str | None = None,
    diagram_data: MCPDiagramData | None = None,
    version_comment: str | None = None,
    branch_id: int | None = None,
    base_rev: str | None = None,
) -> dict:
    """Update a diagram, including replacing its full diagram_data (nodes/edges).

    REVIEW: on products in "propose" mode (the default) a diagram_data change is
    not applied. It is diffed against the current graph and filed as
    node/edge items on your open review branch (or `branch_id`); the result
    says `proposed: true`. A human approves and merges it in the web UI.

    This is the core "draw via AI" tool: compute the complete React Flow graph
    and pass it as `diagram_data` to redraw the diagram. Every node uses
    top-level `type: "custom"`; its architecture subtype belongs in `data.type`
    and must be `process`, `datastore`, `external`, or `boundary`. Edges must
    name their `sourceHandle` and `targetHandle`; select opposing sides based on
    relative node positions and spread connections across suitable ports.
    Passing `version_comment` snapshots a version even if auto-versioning is
    off. For direct writes, pass the `graph_rev` you got from get_diagram as
    `base_rev`: the write is then refused (409) if someone changed the diagram
    in between, instead of overwriting their work."""
    actor = get_mcp_actor(PROPOSE)
    diagram = _diagram_for_write(actor, diagram_id)
    if diagram_data is not None and _proposes(diagram, actor):
        new = diagram_data.model_dump(mode="json", by_alias=True)
        items = _graph_diff_items(diagram.diagram_data, new)
        if not items:
            return {"proposed": False, "note": "No graph changes compared to the current diagram."}
        return _propose(actor, diagram, items, branch_id)
    # Name/description edits (and graph edits in direct mode) apply immediately.
    actor.require(WRITE)
    payload = _partial(
        DiagramUpdate,
        name=name,
        description=description,
        diagram_data=diagram_data.model_dump(mode="json", by_alias=True) if diagram_data is not None else None,
        version_comment=version_comment,
        base_rev=base_rev,
    )
    updated = _call(
        diagrams_router.update_diagram,
        diagram_id=diagram_id,
        diagram=payload,
        current_user=actor.user,
        db=actor.db,
    )
    return _dump(Diagram, updated)


@mcp.tool()
def delete_diagram(diagram_id: int) -> None:
    """Delete a diagram."""
    actor = get_mcp_actor(WRITE)
    _call(diagrams_router.delete_diagram, diagram_id=diagram_id, current_user=actor.user, db=actor.db)


@mcp.tool()
def list_diagram_threats(diagram_id: int) -> list[dict]:
    """List threats identified on a diagram."""
    actor = get_mcp_actor(READ)
    threats = _call(
        diagram_threats_router.list_diagram_threats,
        diagram_id=diagram_id,
        current_user=actor.user,
        db=actor.db,
    )
    return [t.model_dump(mode="json") for t in threats]


@mcp.tool()
def list_diagram_mitigations(diagram_id: int) -> list[dict]:
    """List mitigations attached to a diagram."""
    actor = get_mcp_actor(READ)
    mitigations = _call(
        diagram_mitigations_router.list_diagram_mitigations,
        diagram_id=diagram_id,
        current_user=actor.user,
        db=actor.db,
    )
    return _dump_list(DiagramMitigationWithDetails, mitigations)


@mcp.tool()
def search_threatatlas(q: str) -> dict:
    """Search across products, diagrams, threats, and mitigations by name."""
    actor = get_mcp_actor(READ)
    return _call(
        search_router.global_search,
        q=q,
        limit=20,
        current_user=actor.user,
        db=actor.db,
    )


@mcp.tool()
def list_frameworks() -> list[dict]:
    """List threat-modeling frameworks (e.g. STRIDE, LINDDUN) available to the user."""
    actor = get_mcp_actor(READ)
    frameworks = _call(frameworks_router.list_frameworks, current_user=actor.user, db=actor.db)
    return _dump_list(Framework, frameworks)


@mcp.tool()
def create_custom_framework(name: str, description: str | None = None) -> dict:
    """Create a private threat-modeling framework for the authenticated user."""
    actor = get_mcp_actor(WRITE)
    payload = FrameworkCreate(name=name, description=description)
    created = _call(
        frameworks_router.create_framework,
        framework=payload,
        current_user=actor.user,
        db=actor.db,
    )
    return _dump(Framework, created)


@mcp.tool()
def list_diagram_models(diagram_id: int) -> list[dict]:
    """List the threat-modeling models (framework instances) attached to a diagram."""
    actor = get_mcp_actor(READ)
    models = _call(
        models_router.list_diagram_models,
        diagram_id=diagram_id,
        current_user=actor.user,
        db=actor.db,
    )
    return _dump_list(ModelWithFramework, models)


@mcp.tool()
def create_diagram_model(
    diagram_id: int,
    framework_id: int,
    name: str,
    description: str | None = None,
) -> dict:
    """Create a model binding a diagram to a threat-modeling framework.

    Required before identifying threats or mitigations on a diagram: threats
    and mitigations attach to a model_id, and the model determines which
    framework's threat/mitigation catalog is valid for that diagram."""
    actor = get_mcp_actor(WRITE)
    payload = ModelCreate(
        diagram_id=diagram_id,
        framework_id=framework_id,
        name=name,
        description=description,
    )
    created = _call(models_router.create_model, model_data=payload, current_user=actor.user, db=actor.db)
    return _dump(ModelWithFramework, created)


@mcp.tool()
def list_knowledge_base_mitigations(framework_id: int | None = None) -> list[dict]:
    """List mitigations in the knowledge base, optionally filtered by framework_id."""
    actor = get_mcp_actor(READ)
    mitigations = _call(
        mitigations_router.list_mitigations,
        framework_id=framework_id,
        current_user=actor.user,
        db=actor.db,
    )
    return _dump_list(Mitigation, mitigations)


@mcp.tool()
def list_threats(framework_id: int | None = None, is_custom: bool | None = None) -> list[dict]:
    """List threats in the knowledge base, optionally filtered by framework_id/is_custom."""
    actor = get_mcp_actor(READ)
    threats = _call(
        threats_router.list_threats,
        framework_id=framework_id,
        is_custom=is_custom,
        current_user=actor.user,
        db=actor.db,
    )
    return _dump_list(Threat, threats)


@mcp.tool()
def create_custom_threat(
    framework_id: int,
    name: str,
    description: str | None = None,
    category: str | None = None,
) -> dict:
    """Create a custom threat in a framework's catalog, for when nothing in the knowledge base fits."""
    actor = get_mcp_actor(WRITE)
    payload = ThreatCreate(framework_id=framework_id, name=name, description=description, category=category)
    created = _call(threats_router.create_threat, threat=payload, current_user=actor.user, db=actor.db)
    return _dump(Threat, created)


@mcp.tool()
def identify_threat_on_diagram(
    diagram_id: int,
    model_id: int,
    threat_id: int,
    element_id: str,
    element_type: str,
    likelihood: int | None = None,
    impact: int | None = None,
    status: str = "identified",
    comments: str | None = None,
    branch_id: int | None = None,
) -> dict:
    """Identify a threat on a diagram element.

    REVIEW: in "propose" mode (default) this files an `add_threat` item on your
    review branch instead; put your reasoning in `comments`. Prefer
    propose_changes to batch many threats with rationale and evidence.

    `likelihood` and `impact` (1-5 each) drive automatic risk scoring — the
    response's `risk_score`/`severity` are computed server-side from them."""
    actor = get_mcp_actor(PROPOSE)
    diagram = _diagram_for_write(actor, diagram_id)
    if _proposes(diagram, actor):
        return _propose(actor, diagram, [{"op": "add_threat", "rationale": comments, "payload": {
            "model_id": model_id, "threat_id": threat_id, "element_id": element_id, "element_type": element_type,
            "likelihood": likelihood, "impact": impact, "comments": comments,
        }}], branch_id)
    payload = DiagramThreatCreate(
        diagram_id=diagram_id,
        model_id=model_id,
        threat_id=threat_id,
        element_id=element_id,
        element_type=element_type,
        likelihood=likelihood,
        impact=impact,
        status=status,
        comments=comments,
    )
    created = _call(
        diagram_threats_router.create_diagram_threat,
        diagram_threat=payload,
        current_user=actor.user,
        db=actor.db,
    )
    return _dump(DiagramThreat, created)


@mcp.tool()
def update_diagram_threat(
    diagram_threat_id: int,
    status: str | None = None,
    comments: str | None = None,
    likelihood: int | None = None,
    impact: int | None = None,
    residual_likelihood: int | None = None,
    residual_impact: int | None = None,
    residual_comments: str | None = None,
    rationale: str | None = None,
) -> dict:
    """Update a diagram threat's status/comments and/or risk assessments.

    REVIEW: in "propose" mode (default) this files an `update_threat` item on
    your review branch; explain the change in `rationale`.

    Setting `likelihood`/`impact` (1-5 each) recalculates inherent risk.
    Residual risk is a separate manual reassessment after controls are in place;
    mitigation statuses do not alter either score. Acceptance/approval fields
    remain reserved for human approvers."""
    actor = get_mcp_actor(PROPOSE)
    diagram = _diagram_of(actor, "threat", diagram_threat_id)
    if _proposes(diagram, actor):
        fields = {k: v for k, v in dict(
            status=status, comments=comments, likelihood=likelihood, impact=impact,
            residual_likelihood=residual_likelihood, residual_impact=residual_impact,
            residual_comments=residual_comments,
        ).items() if v is not None}
        return _propose(actor, diagram, [{"op": "update_threat", "rationale": rationale,
                                          "payload": {"diagram_threat_id": diagram_threat_id, **fields}}])
    payload = _partial(
        DiagramThreatUpdate,
        status=status,
        comments=comments,
        likelihood=likelihood,
        impact=impact,
        residual_likelihood=residual_likelihood,
        residual_impact=residual_impact,
        residual_comments=residual_comments,
    )
    updated = _call(
        diagram_threats_router.update_diagram_threat,
        diagram_threat_id=diagram_threat_id,
        diagram_threat=payload,
        current_user=actor.user,
        db=actor.db,
    )
    return _dump(DiagramThreat, updated)


@mcp.tool()
def delete_diagram_threat(diagram_threat_id: int, rationale: str | None = None) -> dict | None:
    """Remove a threat from a diagram element.

    REVIEW: in "propose" mode (default) this only proposes the removal."""
    actor = get_mcp_actor(PROPOSE)
    diagram = _diagram_of(actor, "threat", diagram_threat_id)
    if _proposes(diagram, actor):
        return _propose(actor, diagram, [{"op": "remove_threat", "rationale": rationale,
                                          "payload": {"diagram_threat_id": diagram_threat_id}}])
    _call(
        diagram_threats_router.delete_diagram_threat,
        diagram_threat_id=diagram_threat_id,
        current_user=actor.user,
        db=actor.db,
    )


@mcp.tool()
def add_mitigation_to_diagram(
    diagram_id: int,
    model_id: int,
    mitigation_id: int,
    element_id: str,
    element_type: str,
    threat_id: int | None = None,
    status: str = "proposed",
    comments: str | None = None,
    branch_id: int | None = None,
) -> dict:
    """Attach a mitigation to a diagram element (optionally tied to a specific
    diagram threat via `threat_id` = the diagram_threat id).

    REVIEW: in "propose" mode (default) this files an `add_mitigation` item on
    your review branch instead."""
    actor = get_mcp_actor(PROPOSE)
    diagram = _diagram_for_write(actor, diagram_id)
    if _proposes(diagram, actor):
        return _propose(actor, diagram, [{"op": "add_mitigation", "rationale": comments, "payload": {
            "model_id": model_id, "mitigation_id": mitigation_id, "element_id": element_id,
            "element_type": element_type, "threat_id": threat_id, "status": status, "comments": comments,
        }}], branch_id)
    payload = DiagramMitigationCreate(
        diagram_id=diagram_id,
        model_id=model_id,
        mitigation_id=mitigation_id,
        element_id=element_id,
        element_type=element_type,
        threat_id=threat_id,
        status=status,
        comments=comments,
    )
    created = _call(
        diagram_mitigations_router.create_diagram_mitigation,
        diagram_mitigation=payload,
        current_user=actor.user,
        db=actor.db,
    )
    return _dump(DiagramMitigation, created)


@mcp.tool()
def update_diagram_mitigation_status(
    diagram_mitigation_id: int,
    status: str | None = None,
    comments: str | None = None,
) -> dict:
    """Update a diagram mitigation's status and/or comments.

    REVIEW: in "propose" mode (default) this files an `update_mitigation` item."""
    actor = get_mcp_actor(PROPOSE)
    diagram = _diagram_of(actor, "mitigation", diagram_mitigation_id)
    if _proposes(diagram, actor):
        fields = {k: v for k, v in dict(status=status, comments=comments).items() if v is not None}
        return _propose(actor, diagram, [{"op": "update_mitigation",
                                          "payload": {"diagram_mitigation_id": diagram_mitigation_id, **fields}}])
    payload = _partial(DiagramMitigationUpdate, status=status, comments=comments)
    updated = _call(
        diagram_mitigations_router.update_diagram_mitigation,
        diagram_mitigation_id=diagram_mitigation_id,
        diagram_mitigation=payload,
        current_user=actor.user,
        db=actor.db,
    )
    return _dump(DiagramMitigation, updated)


@mcp.tool()
def create_custom_mitigation(
    framework_id: int,
    name: str,
    description: str | None = None,
    category: str | None = None,
) -> dict:
    """Create a custom mitigation in a framework's catalog, for when nothing in the knowledge base fits."""
    actor = get_mcp_actor(WRITE)
    payload = MitigationCreate(framework_id=framework_id, name=name, description=description, category=category)
    created = _call(mitigations_router.create_mitigation, mitigation=payload, current_user=actor.user, db=actor.db)
    return _dump(Mitigation, created)


@mcp.tool()
def remove_mitigation_from_diagram(diagram_mitigation_id: int, rationale: str | None = None) -> dict | None:
    """Remove a mitigation from a diagram element.

    REVIEW: in "propose" mode (default) this only proposes the removal."""
    actor = get_mcp_actor(PROPOSE)
    diagram = _diagram_of(actor, "mitigation", diagram_mitigation_id)
    if _proposes(diagram, actor):
        return _propose(actor, diagram, [{"op": "remove_mitigation", "rationale": rationale,
                                          "payload": {"diagram_mitigation_id": diagram_mitigation_id}}])
    _call(
        diagram_mitigations_router.delete_diagram_mitigation,
        diagram_mitigation_id=diagram_mitigation_id,
        current_user=actor.user,
        db=actor.db,
    )


@mcp.tool()
def list_component_templates(framework_id: int | None = None) -> list[dict]:
    """List canonical DFD component templates (process, external entity, data
    store, trust boundary, ...) grouped by category, each pre-linked to
    knowledge-base threats/mitigations. Use apply_component_template to draw
    and identify threats/mitigations for one in a single step."""
    actor = get_mcp_actor(READ)
    grouped = _call(
        component_templates_router.list_component_templates,
        framework_id=framework_id,
        current_user=actor.user,
        db=actor.db,
    )
    return [g.model_dump(mode="json") for g in grouped]


@mcp.tool()
def create_component_template(
    name: str,
    slug: str,
    category: str,
    node_type: str,
    icon: str | None = None,
    description: str | None = None,
    threat_ids: list[int] | None = None,
    mitigation_ids: list[int] | None = None,
) -> dict:
    """Create an admin-managed custom component template and optionally link
    knowledge-base threats and mitigations. Requires an administrator token."""
    actor = get_mcp_actor(WRITE)
    payload = ComponentTemplateCreate(
        name=name,
        slug=slug,
        category=category,
        node_type=node_type,
        icon=icon,
        description=description,
        threat_ids=threat_ids or [],
        mitigation_ids=mitigation_ids or [],
    )
    created = _call(
        component_templates_router.create_component_template,
        payload=payload,
        current_user=actor.user,
        db=actor.db,
    )
    return created.model_dump(mode="json")


@mcp.tool()
def apply_component_template(
    template_id: int,
    diagram_id: int,
    model_id: int,
    element_id: str,
    element_type: str = "node",
    threat_ids: list[int] | None = None,
    mitigation_ids: list[int] | None = None,
) -> dict:
    """Attach a component template's knowledge-base threats and mitigations to
    one diagram element in a single atomic call — the fastest way to draw a
    diagram element and identify+mitigate its threats in one step.

    Idempotent: items already attached are silently skipped. Omit
    threat_ids/mitigation_ids to apply everything the template links for the
    model's framework. Note: threats attached this way don't yet have
    likelihood/impact set, so risk_score/severity are null until a follow-up
    update_diagram_threat call sets them.

    REVIEW: in "propose" mode (default) the template's threats and mitigations
    are filed as add_threat/add_mitigation items on your review branch."""
    actor = get_mcp_actor(PROPOSE)
    diagram = _diagram_for_write(actor, diagram_id)
    if _proposes(diagram, actor):
        from app.models import (
            ComponentTemplateMitigation, ComponentTemplateThreat, Mitigation as MitORM,
            Model as ModelORM, Threat as ThreatORM,
        )
        model = actor.db.query(ModelORM).filter(ModelORM.id == model_id, ModelORM.diagram_id == diagram_id).first()
        if model is None:
            raise ValueError("404: model not found on this diagram")
        t_ids = {r.threat_id for r in actor.db.query(ComponentTemplateThreat).filter(ComponentTemplateThreat.component_id == template_id)}
        m_ids = {r.mitigation_id for r in actor.db.query(ComponentTemplateMitigation).filter(ComponentTemplateMitigation.component_id == template_id)}
        if threat_ids is not None:
            t_ids &= set(threat_ids)
        if mitigation_ids is not None:
            m_ids &= set(mitigation_ids)
        threats = actor.db.query(ThreatORM).filter(ThreatORM.id.in_(t_ids), ThreatORM.framework_id == model.framework_id).all() if t_ids else []
        mits = actor.db.query(MitORM).filter(MitORM.id.in_(m_ids), MitORM.framework_id == model.framework_id).all() if m_ids else []
        base = {"model_id": model_id, "element_id": element_id, "element_type": element_type}
        items = [{"op": "add_threat", "rationale": f"From component template #{template_id}", "payload": {**base, "threat_id": t.id}} for t in threats]
        items += [{"op": "add_mitigation", "rationale": f"From component template #{template_id}", "payload": {**base, "mitigation_id": m.id}} for m in mits]
        if not items:
            return {"proposed": False, "note": "Template links nothing for this model's framework."}
        return _propose(actor, diagram, items)
    payload = ApplyTemplateRequest(
        diagram_id=diagram_id,
        model_id=model_id,
        element_id=element_id,
        element_type=element_type,
        threat_ids=threat_ids,
        mitigation_ids=mitigation_ids,
    )
    result = _call(
        component_templates_router.apply_template,
        template_id=template_id,
        payload=payload,
        current_user=actor.user,
        db=actor.db,
    )
    return result.model_dump(mode="json")


@mcp.tool()
def get_product_security_status(
    product_id: int,
    fail_on_critical: bool = False,
    fail_on_unmitigated_high: bool = False,
    min_mitigation_ratio: float | None = None,
) -> dict:
    """Measure a product's overall risk posture: severity breakdown and
    mitigation ratio across all its diagrams' threats, plus a pass/fail verdict
    against the given thresholds — the same check used to gate CI pipelines."""
    actor = get_mcp_actor(READ)
    return _call(
        product_downloads_router.security_status,
        product_id=product_id,
        fail_on_critical=fail_on_critical,
        fail_on_unmitigated_high=fail_on_unmitigated_high,
        min_mitigation_ratio=min_mitigation_ratio,
        current_user=actor.user,
        db=actor.db,
    )


# ── Review branches (agent side) ─────────────────────────────────────────────

class MCPChangeItem(BaseModel):
    """One proposed change. See the `threatatlas://guide/changeset-ops` resource for payload shapes."""

    op: Literal[
        "upsert_node", "delete_node", "upsert_edge", "delete_edge", "add_model",
        "add_threat", "update_threat", "remove_threat",
        "add_mitigation", "update_mitigation", "remove_mitigation",
    ]
    payload: dict = Field(description="Op-specific fields, e.g. add_threat: {model_id, threat_id, element_id, element_type, likelihood?, impact?}.")
    rationale: str | None = Field(default=None, description="Why this change: shown to the human reviewer.")
    evidence: list[dict] | None = Field(
        default=None,
        description='Where in the source this comes from: [{"path": "api/auth.py", "line": 42, "note": "JWT verified here"}].',
    )


@mcp.tool()
def propose_changes(
    diagram_id: int,
    items: list[MCPChangeItem],
    branch_id: int | None = None,
    branch_name: str | None = None,
    summary: str | None = None,
) -> dict:
    """File a batch of proposed changes for human review. This is the main write
    tool for agentic threat modeling and works in every product mode.

    Items go onto `branch_id`, else your newest open branch on this diagram,
    else a new branch named `branch_name`. Nothing changes on the diagram until
    a human approves the items and merges the branch in the ThreatAtlas UI.

    Order matters: items merge in the order given. To reference something
    created earlier in the same branch, use its item id: `model_item_id` (from
    an add_model item) in add_threat/add_mitigation, and `threat_item_id`
    (from an add_threat item) in add_mitigation. Call get_branch to see each
    item's id, status and the reviewer's notes, then revise with new items."""
    actor = get_mcp_actor(PROPOSE)
    diagram = _diagram_for_write(actor, diagram_id)
    if branch_id is None and branch_name:
        cs = changeset_svc.open_changeset(actor.db, diagram, actor.user, branch_name, summary, agent_name=actor.agent_name,
                                          source_repo_url=diagram.source_repo_url, source_commit=diagram.latest_commit)
        branch_id = cs.id
    return _propose(actor, diagram, [i.model_dump(mode="json") for i in items], branch_id)


@mcp.tool()
def list_branches(diagram_id: int, status: Literal["open", "merged", "closed"] | None = None) -> list[dict]:
    """List review branches on a diagram with per-status item counts
    (pending/approved/rejected/applied/failed)."""
    from app.models import ChangeSet
    from app.routers.diagram_versions import check_diagram_access

    actor = get_mcp_actor(READ)
    _call(check_diagram_access, diagram_id, actor.user, actor.db)
    q = actor.db.query(ChangeSet).filter(ChangeSet.diagram_id == diagram_id)
    if status:
        q = q.filter(ChangeSet.status == status)
    return [changeset_svc.serialize(cs, with_items=False) for cs in q.order_by(ChangeSet.id.desc()).all()]


@mcp.tool()
def get_branch(diagram_id: int, branch_id: int) -> dict:
    """Get a review branch with every item's status, the reviewer's note on it,
    and any conflicts with changes made on the main diagram since the branch
    was opened. Use this to learn what the human approved or rejected and why."""
    from app.models import ChangeSet
    from app.routers.diagram_versions import check_diagram_access

    actor = get_mcp_actor(READ)
    _call(check_diagram_access, diagram_id, actor.user, actor.db)
    cs = actor.db.query(ChangeSet).filter(ChangeSet.id == branch_id, ChangeSet.diagram_id == diagram_id).first()
    if cs is None:
        raise ValueError("404: branch not found")
    return changeset_svc.serialize(cs)


@mcp.tool()
def withdraw_proposals(diagram_id: int, branch_id: int, item_ids: list[int] | None = None) -> dict:
    """Withdraw your own pending items (all of them when item_ids is omitted),
    or close the whole branch when it has nothing left. Cannot touch items a
    human already reviewed."""
    from app.models import ChangeSet

    actor = get_mcp_actor(PROPOSE)
    _diagram_for_write(actor, diagram_id)
    cs = actor.db.query(ChangeSet).filter(ChangeSet.id == branch_id, ChangeSet.diagram_id == diagram_id).first()
    if cs is None or cs.status != "open":
        raise ValueError("404: no open branch with that id")
    if cs.author_id != actor.user.id:
        raise ValueError("403: you can only withdraw your own proposals")
    removed = 0
    for item in list(cs.items):
        if item.status == "pending" and (item_ids is None or item.id in item_ids):
            actor.db.delete(item)
            removed += 1
    actor.db.flush()
    actor.db.refresh(cs)
    if not cs.items:
        changeset_svc.close(actor.db, cs, actor.user)
    actor.db.commit()
    publish(diagram_id, {"type": "changeset_updated", "changeset_id": cs.id})
    return {"withdrawn": removed, "branch_status": cs.status}


@mcp.tool()
def list_diagram_versions(diagram_id: int) -> list[dict]:
    """List a diagram's saved versions (newest first): number, comment and time.
    Every merged review branch creates one."""
    from app.routers import diagram_versions as dv_router

    actor = get_mcp_actor(READ)
    rows = _call(dv_router.list_versions, diagram_id=diagram_id, current_user=actor.user, db=actor.db)
    return [r.model_dump(mode="json") if hasattr(r, "model_dump") else r for r in rows]


@mcp.tool()
def link_source(
    diagram_id: int,
    repo_url: str,
    commit_sha: str,
    ref: str | None = None,
) -> dict:
    """Record which repository and commit this diagram models. Call it when you
    start modeling a repo, and again (with the new HEAD) when you come back
    later. The UI then shows how far behind the reviewed model is.

    The first call sets the baseline; later calls only update the latest
    commit seen, and the baseline moves when a human merges your branch."""
    actor = get_mcp_actor(PROPOSE)
    diagram = _diagram_for_write(actor, diagram_id)
    repo_url = repo_url.strip()[:500]
    if not repo_url.startswith(("https://", "http://", "git@", "ssh://")):
        raise ValueError("repo_url must be an https, ssh or git@ URL")
    commit_sha = commit_sha.strip()[:100]
    if diagram.source_repo_url != repo_url or not diagram.source_commit:
        diagram.source_repo_url, diagram.source_commit = repo_url, commit_sha
    diagram.source_ref = (ref or diagram.source_ref or "")[:200] or None
    diagram.latest_commit = commit_sha
    actor.db.commit()
    return {
        "diagram_id": diagram.id,
        "source_repo_url": diagram.source_repo_url,
        "source_ref": diagram.source_ref,
        "source_commit": diagram.source_commit,
        "latest_commit": diagram.latest_commit,
        "stale": diagram.source_commit != diagram.latest_commit,
    }
