"""Records what MCP clients do. Never raises: a logging failure must not fail the call."""

import hashlib
import logging
from datetime import datetime, timedelta, timezone

from mcp.server.auth.provider import AccessToken
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.models import Diagram, Product
from app.models.api_token import ApiToken
from app.models.mcp_oauth import McpEvent, McpOAuthClient

logger = logging.getLogger(__name__)

RETENTION = timedelta(days=90)


def oauth_client_name(db: Session, client_id: str) -> str:
    name = db.query(McpOAuthClient.client_name).filter(McpOAuthClient.client_id == client_id).scalar()
    return (name or "MCP client")[:200]


def record(db: Session, action: str, *, user_id: int, client_name: str, status: str = "ok", **fields) -> None:
    """Save one event in its own transaction, so it neither commits nor depends on
    whatever a failed tool call left behind in `db`."""
    try:
        with Session(bind=db.get_bind()) as log:
            event = McpEvent(action=action[:100], user_id=user_id, client_name=client_name[:200], status=status, **fields)
            log.add(event)
            log.flush()
            if event.id % 500 == 0:
                log.query(McpEvent).filter(McpEvent.created_at < datetime.now(timezone.utc) - RETENTION).delete()
            log.commit()
    except Exception:
        logger.exception("Could not record MCP event %s", action)


def _describe_error(exc: Exception) -> str:
    """A message that is safe to keep: validation and database errors quote the arguments."""
    cause = exc.__cause__ or exc
    if isinstance(cause, ValidationError):
        return "Invalid arguments"
    if cause is exc or isinstance(cause, ValueError):
        return str(cause)[:300]
    return f"Unexpected error ({type(cause).__name__})"


def _target(db: Session, arguments: dict, reveal_name: bool) -> str | None:
    for key, model in (("diagram_id", Diagram), ("product_id", Product)):
        row_id = arguments.get(key)
        if isinstance(row_id, int):
            # A refused call must not reveal the name of something the user can't open.
            name = db.query(model.name).filter(model.id == row_id).scalar() if reveal_name else None
            return (name or f"{model.__name__} {row_id}")[:300]
    return None


def record_tool_call(
    db: Session, token: AccessToken, tool: str, arguments: dict, duration_ms: int, exc: Exception | None
) -> None:
    from app.mcp.oauth_provider import LEGACY_CLIENT_ID

    try:
        error = _describe_error(exc) if exc else None
        status = "ok" if exc is None else "denied" if error.startswith("403") else "error"
        with Session(bind=db.get_bind()) as read:
            source: dict = {"client_name": "Browser session"}
            if token.client_id != LEGACY_CLIENT_ID:
                source = {"client_id": token.client_id, "client_name": oauth_client_name(read, token.client_id)}
            elif token.token.startswith("ta_"):
                digest = hashlib.sha256(token.token.encode()).hexdigest()
                row = read.query(ApiToken).filter(ApiToken.token_hash == digest).first()
                source = {"api_token_id": row.id, "client_name": row.name} if row else {"client_name": "API token"}
            target = _target(read, arguments, reveal_name=exc is None)
    except Exception:
        logger.exception("Could not describe MCP call %s", tool)
        return
    record(db, tool, user_id=int(token.subject), status=status, error=error, target=target, duration_ms=duration_ms, **source)
