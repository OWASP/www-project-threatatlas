"""Per-request actor propagation for MCP tool bodies.

FastMCP dispatches each tool call on the event loop with no request object
passed to the tool function. The authenticated user comes from the mcp SDK's
own auth contextvar (set by AuthContextMiddleware once
ThreatAtlasOAuthProvider.load_access_token resolves the bearer token); the
per-request DB session is ours to manage since the SDK has no concept of "a
SQLAlchemy session for this request" — McpDbSessionMiddleware (see
app/mcp/db_session_middleware.py) sets/resets it here.
"""

from contextvars import ContextVar, Token
from typing import NamedTuple

from mcp.server.auth.middleware.auth_context import get_access_token
from sqlalchemy.orm import Session

from app.auth.dependencies import DEFAULT_PASSWORD_MESSAGE
from app.models import User


READ, PROPOSE, WRITE = "mcp:read", "mcp:propose", "mcp:write"
ALL_SCOPES = [READ, PROPOSE, WRITE]
# Granted when a client asks for nothing specific: agents can read and
# propose, but writing directly needs an explicit grant on the consent screen.
DEFAULT_SCOPES = [READ, PROPOSE]
LEGACY_SCOPE = "mcp"  # tokens issued before scopes existed: full access


def effective_scopes(scopes: list[str] | None) -> set[str]:
    granted = set(scopes or [])
    if LEGACY_SCOPE in granted:
        granted |= set(ALL_SCOPES)
    if PROPOSE in granted or WRITE in granted:
        granted.add(READ)
    return granted


class McpActor(NamedTuple):
    user: User
    db: Session
    client_id: str | None = None
    scopes: frozenset[str] = frozenset(ALL_SCOPES)

    def require(self, scope: str) -> None:
        if scope not in self.scopes:
            raise ValueError(
                f"403: this connection lacks the {scope} permission. "
                f"Reconnect the MCP client and grant it on the ThreatAtlas consent screen."
            )

    @property
    def agent_name(self) -> str:
        """Human-readable name of the connected MCP client (from OAuth registration)."""
        from app.models.mcp_oauth import McpOAuthClient

        if self.client_id:
            row = self.db.query(McpOAuthClient).filter(McpOAuthClient.client_id == self.client_id).first()
            if row is not None and row.client_name:
                return row.client_name[:200]
        return "MCP agent"


_db: ContextVar[Session] = ContextVar("mcp_db_session")


def set_mcp_db_session(db: Session) -> Token:
    """Set the DB session for this request and return a token for reset_mcp_db_session()."""
    return _db.set(db)


def reset_mcp_db_session(token: Token) -> None:
    _db.reset(token)


def get_mcp_db_session() -> Session:
    """Return the per-request DB session opened by McpDbSessionMiddleware.

    Used by ThreatAtlasOAuthProvider, whose Protocol methods are called
    directly by the SDK's Starlette routes (/authorize, /token, /register,
    /revoke) rather than through FastAPI's Depends() — but those routes all
    live on the same mcp.streamable_http_app() that McpDbSessionMiddleware
    wraps (see app/mcp/server.py), so the session is already set by the time
    any of these methods run.
    """
    return _db.get()


def get_mcp_actor(scope: str = READ) -> McpActor:
    """Return the (user, db) for the in-flight, already-authenticated MCP call,
    after checking the token carries `scope`.

    Raises LookupError if called outside an authenticated MCP request, or if
    the access token's subject no longer maps to an active user — both would
    be bugs in the auth wiring, not a normal error path.
    """
    access_token = get_access_token()
    if access_token is None or access_token.subject is None:
        raise LookupError("no authenticated MCP actor for this request")

    db = _db.get()
    user = db.query(User).filter(User.id == int(access_token.subject)).first()
    if user is None or not user.is_active:
        raise LookupError("MCP access token subject does not map to an active user")
    if user.must_change_password:
        raise ValueError(f"403: {DEFAULT_PASSWORD_MESSAGE}")
    actor = McpActor(
        user=user, db=db, client_id=access_token.client_id, scopes=frozenset(effective_scopes(access_token.scopes))
    )
    actor.require(scope)
    return actor
