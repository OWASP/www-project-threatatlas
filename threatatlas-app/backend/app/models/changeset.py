from sqlalchemy import Column, Integer, String, Text, DateTime, ForeignKey, JSON
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from app.database import Base


class ChangeSet(Base):
    """A named branch of proposed changes to one diagram.

    Agents (over MCP) and humans add items to an open branch; nothing touches
    the real diagram until a human approves items and merges the branch.
    `base_version` is the diagram's current_version when the branch was cut,
    used to detect elements that changed on main in the meantime.
    """

    __tablename__ = "changesets"

    id = Column(Integer, primary_key=True, index=True)
    diagram_id = Column(Integer, ForeignKey("diagrams.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String(200), nullable=False)
    summary = Column(Text, nullable=True)
    status = Column(String(20), nullable=False, default="open")  # open | merged | closed
    base_version = Column(Integer, nullable=False, default=0)
    base_data = Column(JSON, nullable=True)  # main's diagram_data when the branch was cut (conflict detection)
    author_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    agent_name = Column(String(200), nullable=True)  # MCP client name, null for humans
    source_repo_url = Column(String(500), nullable=True)
    source_commit = Column(String(100), nullable=True)
    merged_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    merged_at = Column(DateTime(timezone=True), nullable=True)
    merged_version = Column(Integer, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    diagram = relationship("Diagram")
    author = relationship("User", foreign_keys=[author_id])
    items = relationship("ChangeSetItem", back_populates="changeset", cascade="all, delete-orphan", order_by="ChangeSetItem.id")


class ChangeSetItem(Base):
    """One reviewable change inside a branch (see services/changeset_service.OPS)."""

    __tablename__ = "changeset_items"

    id = Column(Integer, primary_key=True, index=True)
    changeset_id = Column(Integer, ForeignKey("changesets.id", ondelete="CASCADE"), nullable=False, index=True)
    op = Column(String(40), nullable=False)
    payload = Column(JSON, nullable=False)
    rationale = Column(Text, nullable=True)
    evidence = Column(JSON, nullable=True)  # [{path, line, note}]
    status = Column(String(20), nullable=False, default="pending")  # pending | approved | rejected | applied | failed
    review_note = Column(Text, nullable=True)
    reviewer_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    reviewed_at = Column(DateTime(timezone=True), nullable=True)
    result_id = Column(Integer, nullable=True)  # id of the created DiagramThreat/DiagramMitigation
    error = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    changeset = relationship("ChangeSet", back_populates="items")
    reviewer = relationship("User", foreign_keys=[reviewer_id])
