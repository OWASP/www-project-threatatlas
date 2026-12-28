# Agentic threat modeling: roadmap

Goal: a user starts ThreatAtlas, connects their own agent (Claude Code, Codex, Cursor…) over MCP, and says
"threat model repo X". The agent drafts a DFD, then threats, then mitigations, all as **proposals on a
branch**. Humans review, comment, approve or reject in the UI. Nothing reaches `main` without a human.

## Status (2026-12-08, branch `feat/agentic-review`)

Built:
- **Review branches** (`changesets` and `changeset_items`) with per-item review, conflict detection
  against main, merge into one version, and live WebSocket events.
- **MCP**: writes become proposals by default (`products.agent_write_mode`). New tools:
  `propose_changes`, `list_branches`, `get_branch`, `withdraw_proposals`, `list_diagram_versions`,
  `link_source`. Also the `threat_model_repo` prompt and the guide resources.
- **Repo grounding**: `diagrams.source_*` fields, a staleness check, and per-item `evidence`.
- **Built-in assistant**: temperature and max_tokens are now applied, prompt-injection guard,
  current model ids.
- **Review UI**: Review panel, canvas preview, source badge and the write-mode setting.
- **Built-in assistant** proposals are filed on a review branch in review mode (`status: filed` on the chat card).
- **MCP scopes** `mcp:read` / `mcp:propose` / `mcp:write`, chosen on the OAuth consent screen and per API token.
- **AGENTS.md** and the `skills/threatatlas-threat-model` skill.
- **Safe saves**: a canvas save carries the `graph_rev` it started from and gets a 409 if the diagram changed since.
- **Clean merges**: no threats or mitigations on missing elements; a branch with failed items stays open for a retry.
- **API token scopes** apply to the REST API as well as MCP.

Design choices that differ from the phases below:
- A *branch* is a changeset, not a second copy of the diagram. It is a list of items
  replayed on main at merge time. That gives branching and conflicts without forking
  threats and mitigations.
- Items are reviewed one at a time, and conflicts are resolved per element (keep main or take the branch).

Not built yet:
- Redis fan-out for live events across several backend workers.

## Where we were

| Area | State | Gap |
|---|---|---|
| MCP server | 30+ tools, OAuth, RBAC reused from REST (`app/mcp/tools.py`) | Every write is **direct**. An agent can redraw a diagram or delete threats with no review. |
| Human approval | In-app AI agent proposes; user approves (`AIMessage.proposals`, `routers/ai_conversations.py`). Risk-acceptance approvals (`routers/approvals.py`). | Proposals are JSON blobs on chat messages, not first-class. MCP agents can't use them. |
| Versioning | Linear snapshots per diagram incl. threats/mitigations (`DiagramVersion`, compare, restore, diff canvas) | No branches, no parent pointer, no merge, no "who/what agent made this". |
| Repo context | None | The diagram has no link to the repo/commit it describes, so it can't go stale-aware. |
| Collaboration | WebSocket presence and cursors | No live push when an agent changes things; reviewers must refresh. |

## Design in one picture

```
main ──v1──v2────────────v5 (merge)───
          \               /
 agent/repo-x ──p1──p2──p3      ← agent writes here; each pN is a changeset
                    │
               review queue (UI): approve / reject / comment per item
```

Three concepts, no more:

1. **Branch**: a named line of a diagram's history. `main` is protected: only a merge writes to it.
2. **Changeset**: one agent (or human) step on a branch: "add 6 nodes, 9 flows", "add 14 STRIDE threats".
   It holds a list of **items**, each one reviewable on its own: add node, add threat, set risk, add mitigation…
3. **Review**: each item is `pending | approved | rejected` with comments. Merging a branch applies approved
   items to `main` and creates a normal `DiagramVersion` there.

The existing `DiagramVersion` stays the snapshot format; branches just give it a parent.

## Phases

### Phase 1: Agent writes become proposals (the human-in-the-loop core)

The biggest win, and the smallest change. Everything else builds on it.

- New tables `changesets` (diagram_id, branch_id, author_user_id, agent_name, summary, status, created_at)
  and `changeset_items` (changeset_id, op, payload JSON, status, reviewer_id, review_note).
  `op` is a small enum: `upsert_node`, `delete_node`, `upsert_edge`, `delete_edge`, `add_threat`,
  `update_threat`, `add_mitigation`, `update_mitigation`.
- Move the in-app agent's `AIMessage.proposals` onto the same tables, so there is **one** review queue for the
  built-in agent and for external MCP agents.
- MCP: add `propose_changeset(diagram_id, summary, items[])` and make the existing write tools
  (`update_diagram`, `identify_threat_on_diagram`, `add_mitigation_to_diagram`, …) create proposals by default.
  Direct writes stay available only behind a per-product setting `agent_write_mode = propose | direct`
  (default `propose`). This keeps old integrations working when an admin opts in.
- MCP read tools: `get_changeset_status(id)`, `list_review_comments(diagram_id)`, so the agent can see what the
  human rejected and why, and revise. This is the conversation loop.
- UI: a **Review** panel on the diagram page: the changeset list, per-item approve/reject/comment, "approve all",
  and a canvas overlay (reuse `DiagramDiffCanvas`) showing proposed nodes and edges as ghosted/green.
- Audit: every item records `agent_name` (from the MCP client info / OAuth client) plus the human who approved it.

Done when: an MCP agent drafts a DFD and 10 threats, none appear on the real diagram until a user approves
them, and a rejection with a comment is readable by the agent through MCP.

### Phase 2: Branching for DFDs

- `diagram_branches` (diagram_id, name, head_version_id, base_version_id, created_by, status `open|merged|closed`).
  `DiagramVersion` gets `branch_id` and `parent_version_id`. Migrate existing versions to a `main` branch.
- Agent work defaults to a new branch per session: `agent/<client>/<yyyy-mm-dd>-<topic>`.
  MCP tools: `create_branch`, `list_branches`, and an optional `branch` arg on read/propose tools.
- Merge = apply approved items onto `main`'s head. Conflicts only exist on the same `element_id` changed on both
  sides. Show them in the UI and let the human pick. No automatic 3-way merge of layout. Positions take the branch
  side unless the human changes it.
- UI: a branch switcher in the diagram header, a "compare to main" button (the compare view exists already), and
  a merge dialog that lists items and any conflicts.
- `main` protection: product owners choose required approvers (reuse the approver role from risk acceptance).

Done when: two agents (or an agent and a human) work on separate branches of one diagram, and a reviewer merges
one, then the other with a visible conflict on one shared node.

### Phase 3: Repo-grounded modeling

This makes it "practical" and is what separates ThreatAtlas from a one-shot skill.

- `diagram_sources` (diagram_id, repo_url, ref, commit_sha, paths[]): records what the model was derived from.
  Agents set it through MCP `link_source(diagram_id, repo_url, commit_sha)`.
- Evidence on items: each proposed node, flow and threat can carry `evidence: [{path, line, snippet_hash}]`.
  The review panel shows "why the agent thinks this", e.g. `api/auth.py:42` for a JWT trust boundary.
- Staleness: when the agent (or CI, see `docs/ci-integration.md`) reports a newer commit, it calls
  `propose_changeset` on a fresh branch with only the delta. The UI shows "model is N commits behind".
- Ship an **MCP prompt** (`threat_model_repo`) that tells any agent the method: inventory the repo → propose the
  DFD → wait for approval → STRIDE per element → propose risk scores → propose mitigations. Agents need the
  workflow spelled out more than they need more tools.

### Phase 4: Live collaboration polish

- Broadcast changeset and review events over the existing diagram WebSocket (`routers/collaboration.py`), so
  reviewers see agent proposals appear live and agents get pushed state.
- Show the agent as a participant in presence ("Claude Code, via Ali, is proposing…").
- Comments thread on any element, threat or item, readable and writable via MCP (`CommentSection` exists already).
- Notifications: "6 items await your review" via the existing notification bell.

### Later, only if asked

- Export or import the model as files in the repo (the CycloneDX TM-BOM from #58 is the natural format), so the
  threat model can also live in git.
- Rate limiting and token scopes for MCP clients (`propose` vs `direct` write scopes).
- Multi-diagram changesets (a system plus its sub-diagrams).

## Order and size (rough)

| Phase | Backend | Frontend | Depends on |
|---|---|---|---|
| 1 Proposals + review | M: 2 tables, MCP tool changes, migrate in-app proposals | M: review panel, ghost overlay | — |
| 2 Branches | M: 1 table, 2 columns, merge service | M: switcher, merge dialog | 1 |
| 3 Repo grounding | S: sources table, evidence field, MCP prompt | S: evidence display, staleness badge | 1 |
| 4 Live collab | S: emit events | S–M: live updates, presence | 1 |

Phases 2, 3 and 4 are independent of each other once phase 1 has landed.

## Decisions to make before starting

1. Default `agent_write_mode`: `propose` for everyone (safer, breaks existing direct-write integrations) or
   `direct` with opt-in review? Recommended: `propose`.
2. Is item-level review needed, or is changeset-level approve/reject enough for v1? Item-level is more work but
   matches how people review 40 generated threats.
3. Merge conflicts: is "human picks a side per element" acceptable, or do layouts need real merging?
