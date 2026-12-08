# Agents working with ThreatAtlas

ThreatAtlas is a collaborative threat-modeling tool for people and AI agents.
Agents connect over MCP (`threatatlas-app/docs/mcp.md`). By default every
agent write becomes a proposal on a review branch, which a person approves and
merges in the web UI.

- To threat model a repository, use the `threat_model_repo` MCP prompt, or the
  skill in `skills/threatatlas-threat-model/` (copy it into your agent's skills folder, e.g. `~/.claude/skills/`).
- Payload shapes for `propose_changes` are in the
  `threatatlas://guide/changeset-ops` MCP resource.

## Developing this repo

- App code is in `threatatlas-app/`: FastAPI backend in `backend/`, React and Vite frontend in `frontend/`.
- Run the app with `docker compose up -d` from `threatatlas-app/`. The UI is at http://localhost:3001.
- Backend tests need Postgres on localhost:5432. Run `docker compose up -d postgres redis`, then
  `cd backend && pdm install --dev && pdm run pytest -q tests/<file>`.
- Frontend checks run in Docker: `docker build --target builder -t ta-builder frontend`.
- Schema changes need an Alembic migration in `backend/alembic/versions/`. Keep a single head.
- MCP tools in `backend/app/mcp/tools.py` call the REST router functions, so RBAC and audit
  logging apply. Write tools must respect `product.agent_write_mode`.
- Never expose approve or merge over MCP.
