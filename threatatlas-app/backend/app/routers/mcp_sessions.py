"""MCP for signed-in people: approving a client, and Settings → MCP (how to connect,
which clients have access, and what they did)."""

import secrets
from datetime import datetime, timezone
from typing import Literal
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Query, status
from mcp.server.auth.provider import construct_redirect_uri
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.auth.dependencies import get_current_user
from app.auth.permissions import require_admin
from app.config import settings
from app.database import get_db
from app.mcp.context import ALL_SCOPES, LEGACY_SCOPE, READ, effective_scopes
from app.mcp.oauth_provider import AUTH_CODE_TTL
from app.models import User
from app.models.api_token import ApiToken
from app.models.mcp_oauth import (
    McpAccessToken,
    McpAuthorizationCode,
    McpEvent,
    McpPendingAuthorization,
    McpRefreshToken,
)
from app.services.audit import log_event
from app.services.mcp_activity import oauth_client_name, record

router = APIRouter(prefix="/mcp", tags=["mcp"])


class McpConfig(BaseModel):
    endpoint: str


class McpSession(BaseModel):
    kind: Literal["oauth", "token"]
    key: str  # OAuth client id, or API token id
    user_id: int
    user_name: str
    client_name: str
    scopes: list[str]
    signed_in_at: datetime | None = None
    last_used_at: datetime | None = None
    expires_at: datetime | None = None


class McpEventRead(BaseModel):
    id: int
    user_name: str | None = None
    client_name: str
    action: str
    target: str | None = None
    status: str
    error: str | None = None
    duration_ms: int | None = None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class McpAuthorization(BaseModel):
    client_name: str
    redirect_to: str  # where approving sends the browser, so a look-alike client can be spotted
    scopes: list[str]


class McpDecision(BaseModel):
    approve: bool
    scopes: list[str] = []


class McpDecisionResult(BaseModel):
    redirect_url: str


def _pending(db: Session, req: str) -> McpPendingAuthorization:
    pending = db.query(McpPendingAuthorization).filter(McpPendingAuthorization.id == req).first()
    if pending is None or pending.expires_at < datetime.now(timezone.utc):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="This request has expired. Connect again from your agent.")
    # Anyone can register a client, and the web app navigates to this address:
    # these schemes would run the client's code inside ThreatAtlas.
    if urlparse(pending.redirect_uri).scheme.lower() in {"javascript", "data", "vbscript", "blob", "file"}:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="This client uses an unsafe return address.")
    return pending


def _requested(pending: McpPendingAuthorization) -> list[str]:
    """What the client may get: what it asked for, with the legacy "mcp" (or nothing) meaning everything."""
    asked = set(pending.scopes or [LEGACY_SCOPE])
    return [scope for scope in ALL_SCOPES if LEGACY_SCOPE in asked or scope in asked]


@router.get("/authorizations/{req}", response_model=McpAuthorization)
def get_authorization(req: str, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """The client waiting for this person's approval (see ThreatAtlasOAuthProvider.authorize)."""
    pending = _pending(db, req)
    target = urlparse(pending.redirect_uri)
    return McpAuthorization(
        client_name=oauth_client_name(db, pending.client_id),
        redirect_to=target.netloc or f"{target.scheme}:",
        scopes=_requested(pending),
    )


@router.post("/authorizations/{req}", response_model=McpDecisionResult)
def decide_authorization(
    req: str, decision: McpDecision, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)
):
    """Approve or deny. API tokens can't: see _HUMAN_ONLY_AREAS."""
    pending = _pending(db, req)
    if decision.approve:
        code = secrets.token_urlsafe(32)
        allowed = _requested(pending)
        db.add(McpAuthorizationCode(
            code=code,
            client_id=pending.client_id,
            subject=str(current_user.id),
            redirect_uri=pending.redirect_uri,
            redirect_uri_provided_explicitly=pending.redirect_uri_provided_explicitly,
            scopes=[s for s in allowed if s == READ or s in decision.scopes],
            code_challenge=pending.code_challenge,
            resource=pending.resource,
            expires_at=datetime.now(timezone.utc) + AUTH_CODE_TTL,
        ))
        answer = {"code": code}
    else:
        answer = {"error": "access_denied"}
    url = construct_redirect_uri(pending.redirect_uri, **answer, state=pending.state)
    db.delete(pending)
    db.commit()
    return McpDecisionResult(redirect_url=url)


@router.get("/config", response_model=McpConfig)
def get_config(current_user: User = Depends(get_current_user)):
    # The address OAuth clients must use: it has to match the issuer exactly.
    return McpConfig(endpoint=f"{settings.backend_base_url.rstrip('/')}/mcp/")


def _live(model, now: datetime):
    return or_(model.expires_at.is_(None), model.expires_at > now)


@router.get("/sessions", response_model=list[McpSession])
def list_sessions(
    everyone: bool = False,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Clients that can use MCP right now. MCP requests are stateless, so this is
    who holds valid access, not who has a connection open."""
    if everyone:
        require_admin(current_user)
    users = db.query(User).filter(User.is_active.is_(True))
    if not everyone:
        users = users.filter(User.id == current_user.id)
    names = {u.id: u.full_name or u.username for u in users}
    subjects = [str(uid) for uid in names]
    now = datetime.now(timezone.utc)

    access = db.query(McpAccessToken).filter(McpAccessToken.subject.in_(subjects), _live(McpAccessToken, now)).all()
    refresh = (
        db.query(McpRefreshToken)
        .filter(McpRefreshToken.subject.in_(subjects), McpRefreshToken.revoked.is_(False), _live(McpRefreshToken, now))
        .all()
    )
    grants: dict[tuple[str, str], list] = {}
    for row in [*access, *refresh]:
        grants.setdefault((row.client_id, row.subject), []).append(row)

    signed_in = {
        (client_id, subject): at
        for client_id, subject, at in db.query(
            McpAuthorizationCode.client_id, McpAuthorizationCode.subject, func.max(McpAuthorizationCode.created_at)
        )
        .filter(McpAuthorizationCode.subject.in_(subjects), McpAuthorizationCode.used.is_(True))
        .group_by(McpAuthorizationCode.client_id, McpAuthorizationCode.subject)
    }
    used = {
        (client_id, token_id, uid): at
        for client_id, token_id, uid, at in db.query(
            McpEvent.client_id, McpEvent.api_token_id, McpEvent.user_id, func.max(McpEvent.created_at)
        )
        .filter(McpEvent.user_id.in_(names))
        .group_by(McpEvent.client_id, McpEvent.api_token_id, McpEvent.user_id)
    }

    sessions = []
    for (client_id, subject), rows in grants.items():
        newest = max(rows, key=lambda r: r.created_at)
        uid = int(subject)
        sessions.append(McpSession(
            kind="oauth", key=client_id, user_id=uid, user_name=names[uid],
            client_name=oauth_client_name(db, client_id),
            scopes=sorted(effective_scopes(newest.scopes)),
            signed_in_at=signed_in.get((client_id, subject)),
            last_used_at=max(filter(None, [used.get((client_id, None, uid)), newest.created_at])),
            expires_at=None if any(r.expires_at is None for r in rows) else max(r.expires_at for r in rows),
        ))

    # Tokens made for CI never touch MCP; list only those that have.
    token_ids = [token_id for _, token_id, _ in used if token_id is not None]
    for row in db.query(ApiToken).filter(ApiToken.id.in_(token_ids), ApiToken.user_id.in_(names), _live(ApiToken, now)):
        sessions.append(McpSession(
            kind="token", key=str(row.id), user_id=row.user_id, user_name=names[row.user_id],
            client_name=row.name,
            scopes=sorted(effective_scopes([LEGACY_SCOPE] if row.mcp_scopes is None else row.mcp_scopes)),
            signed_in_at=row.created_at,
            last_used_at=used.get((None, row.id, row.user_id)),
            expires_at=row.expires_at,
        ))
    return sorted(sessions, key=lambda s: s.last_used_at, reverse=True)


@router.delete("/sessions/{kind}/{key}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_session(
    kind: Literal["oauth", "token"],
    key: str,
    user_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Cut a client off at once. Your own, or anyone's for an admin."""
    if user_id != current_user.id:
        require_admin(current_user)
    source: dict = {}
    if kind == "oauth":
        subject = str(user_id)
        name = oauth_client_name(db, key)
        source["client_id"] = key
        found = db.query(McpAccessToken).filter_by(client_id=key, subject=subject).delete()
        found += db.query(McpRefreshToken).filter_by(client_id=key, subject=subject, revoked=False).update({"revoked": True})
        # A code still waiting to be exchanged would bring the access straight back.
        db.query(McpAuthorizationCode).filter_by(client_id=key, subject=subject, used=False).update({"used": True})
    else:
        row = db.query(ApiToken).filter_by(id=int(key), user_id=user_id).first() if key.isdecimal() and len(key) < 10 else None
        found = row is not None
        if row:
            name = row.name
            source["api_token_id"] = row.id
            db.delete(row)
    if not found:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    log_event(db, "mcp_access_revoked", entity_type="mcp_client", entity_name=name, user_id=current_user.id,
              details={"owner_id": user_id})
    db.commit()
    record(db, "access_revoked", user_id=user_id, client_name=name, **source)


@router.get("/activity", response_model=list[McpEventRead])
def list_activity(
    everyone: bool = False,
    before_id: int | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Tool calls and sign-ins, newest first."""
    if everyone:
        require_admin(current_user)
    query = db.query(McpEvent, User).outerjoin(User, User.id == McpEvent.user_id)
    if not everyone:
        query = query.filter(McpEvent.user_id == current_user.id)
    if before_id is not None:
        query = query.filter(McpEvent.id < before_id)
    result = []
    for event, user in query.order_by(McpEvent.id.desc()).limit(limit):
        item = McpEventRead.model_validate(event)
        item.user_name = (user.full_name or user.username) if user else None
        result.append(item)
    return result
