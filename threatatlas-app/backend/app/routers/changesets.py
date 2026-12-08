"""Review branches ("changesets"): proposals from agents and humans awaiting approval.

Review and merge live only here (REST, used by the web UI) and are never
exposed over MCP, so an agent cannot approve its own proposals.
"""

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.auth.dependencies import get_current_user, security
from app.database import get_db
from app.models import ChangeSet, User as UserModel
from app.routers.diagram_versions import check_diagram_access, check_diagram_edit
from app.services import changeset_service as svc
from app.services.collab_events import publish

router = APIRouter(prefix="/diagrams", tags=["changesets"])


class ItemIn(BaseModel):
    op: str
    payload: dict
    rationale: str | None = None
    evidence: list[dict] | None = None


class ChangeSetCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    summary: str | None = None
    items: list[ItemIn] = []


class ReviewIn(BaseModel):
    item_ids: list[int] | None = None  # None = all pending
    decision: str
    note: str | None = None


class MergeIn(BaseModel):
    resolutions: dict[str, str] = {}


def human_user(
    credentials: HTTPAuthorizationCredentials = Depends(security),
    current_user: UserModel = Depends(get_current_user),
) -> UserModel:
    """Review/merge need an interactive login. Long-lived API tokens (ta_) are
    what agents and CI hold, so they can propose but never approve."""
    if credentials.credentials.startswith("ta_"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Reviewing requires a signed-in user, not an API token")
    return current_user


def _load(db: Session, diagram_id: int, changeset_id: int) -> ChangeSet:
    cs = db.query(ChangeSet).filter(ChangeSet.id == changeset_id, ChangeSet.diagram_id == diagram_id).first()
    if not cs:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Branch not found")
    return cs


def _bad(exc: svc.ChangeSetError):
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@router.get("/{diagram_id}/changesets")
def list_changesets(
    diagram_id: int,
    status_filter: str | None = None,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    check_diagram_access(diagram_id, current_user, db)
    q = db.query(ChangeSet).filter(ChangeSet.diagram_id == diagram_id)
    if status_filter:
        q = q.filter(ChangeSet.status == status_filter)
    return [svc.serialize(cs, with_items=False) for cs in q.order_by(ChangeSet.id.desc()).all()]


@router.post("/{diagram_id}/changesets", status_code=status.HTTP_201_CREATED)
def create_changeset(
    diagram_id: int,
    body: ChangeSetCreate,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    diagram = check_diagram_edit(diagram_id, current_user, db)
    try:
        cs = svc.open_changeset(db, diagram, current_user, body.name, body.summary)
        svc.add_items(db, cs, [i.model_dump() for i in body.items])
    except svc.ChangeSetError as exc:
        db.rollback()
        raise _bad(exc)
    db.commit()
    db.refresh(cs)
    publish(diagram_id, {"type": "changeset_updated", "changeset_id": cs.id})
    return svc.serialize(cs)


@router.get("/{diagram_id}/changesets/{changeset_id}")
def get_changeset(
    diagram_id: int,
    changeset_id: int,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    check_diagram_access(diagram_id, current_user, db)
    return svc.serialize(_load(db, diagram_id, changeset_id))


@router.get("/{diagram_id}/changesets/{changeset_id}/preview")
def preview_changeset(
    diagram_id: int,
    changeset_id: int,
    current_user: UserModel = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Main's graph with this branch's pending+approved graph items applied."""
    check_diagram_access(diagram_id, current_user, db)
    return svc.preview_graph(_load(db, diagram_id, changeset_id))


@router.post("/{diagram_id}/changesets/{changeset_id}/review")
def review_changeset(
    diagram_id: int,
    changeset_id: int,
    body: ReviewIn,
    current_user: UserModel = Depends(human_user),
    db: Session = Depends(get_db),
):
    check_diagram_edit(diagram_id, current_user, db)
    cs = _load(db, diagram_id, changeset_id)
    try:
        n = svc.review_items(db, cs, current_user, body.item_ids, body.decision, body.note)
    except svc.ChangeSetError as exc:
        raise _bad(exc)
    db.commit()
    publish(diagram_id, {"type": "changeset_updated", "changeset_id": cs.id})
    return {"updated": n, "changeset": svc.serialize(cs)}


@router.post("/{diagram_id}/changesets/{changeset_id}/merge")
def merge_changeset(
    diagram_id: int,
    changeset_id: int,
    body: MergeIn | None = None,
    current_user: UserModel = Depends(human_user),
    db: Session = Depends(get_db),
):
    check_diagram_edit(diagram_id, current_user, db)
    cs = _load(db, diagram_id, changeset_id)
    try:
        result = svc.merge(db, cs, current_user, (body or MergeIn()).resolutions)
    except svc.ChangeSetError as exc:
        raise _bad(exc)
    db.refresh(cs)
    publish(diagram_id, {"type": "diagram_saved", "source": "changeset_merge", "changeset_id": cs.id})
    return {**result, "changeset": svc.serialize(cs)}


@router.post("/{diagram_id}/changesets/{changeset_id}/close")
def close_changeset(
    diagram_id: int,
    changeset_id: int,
    current_user: UserModel = Depends(human_user),
    db: Session = Depends(get_db),
):
    check_diagram_edit(diagram_id, current_user, db)
    cs = _load(db, diagram_id, changeset_id)
    try:
        svc.close(db, cs, current_user)
    except svc.ChangeSetError as exc:
        raise _bad(exc)
    db.commit()
    publish(diagram_id, {"type": "changeset_updated", "changeset_id": cs.id})
    return svc.serialize(cs, with_items=False)
