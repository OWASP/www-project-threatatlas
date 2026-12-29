# ThreatAtlas Installation Guide

This guide explains how to install, configure, and run **ThreatAtlas** for both local usage and production environments.

---

## 🚀 Quick Start (Docker)

The recommended way to run ThreatAtlas is using Docker Compose. This starts the web application, the API, and the database automatically.

### 1. Prerequisites
- [Docker](https://docs.docker.com/get-docker/) (v24+)
- [Docker Compose](https://docs.docker.com/compose/install/) (v2+)

### 2. Run the Application
```bash
git clone https://github.com/OWASP/www-project-threatatlas.git
cd www-project-threatatlas/threatatlas-app

# (Optional) copy and edit the environment file before starting
cp .env.example .env

# Build and start services
docker compose up -d
```

### 3. Access
- **Frontend**: [http://localhost:3001](http://localhost:3001)
- **Backend API**: [http://localhost:8000](http://localhost:8000) (Docs at `/docs`)

### 4. First Login

A default admin account is created automatically on first run:

| Field | Value |
|---|---|
| Email | `admin@acme.com` |
| Password | `Admin@1234` |

You are asked to choose a new password at first login. Until you do, the account can't be used for anything else, including the API and MCP.

---

## ⚙️ Configuration

ThreatAtlas uses a `.env` file for configuration. Copy the example and update it as needed:

```bash
cp .env.example .env
```

### Environment Files

| Setup | Root `.env` | `backend/.env` | `frontend/.env` |
|---|---|---|---|
| Docker Compose | Yes | No | No |
| Local dev (no Docker) | No | Yes | Yes |

### Important Settings:
- **`SECRET_KEY`**: Signs logins and encrypts stored secrets. Leave it empty and a random key is generated on first
  start and kept in the `backend_data` volume (`backend/data/` without Docker). Back it up with your database: without
  it, stored AI, SSO and Jira credentials have to be entered again. Set it yourself if you run several backend instances.
- **`POSTGRES_PASSWORD`**: Change the default before any shared or production deployment.
- **`SMTP Settings`**: Required for email invitation links to work.
- **`VITE_API_URL`**: Leave empty for the recommended same-origin Docker setup.
  Set an absolute URL only when the API is intentionally exposed on a separate
  public origin. The value is compiled into the frontend image at build time.
- **`BACKEND_BASE_URL`**: Must be set to your backend's real public origin before enabling the [MCP server](mcp.md) — it's used as the OAuth issuer for AI assistant logins.

---

## 🛡️ Production Deployment

For production environments, ensure the following:

1. **Security**: Update the `POSTGRES_PASSWORD`.
2. **Debug Mode**: Set `DEBUG=False` in your `.env`.
3. **HTTPS**: Use a reverse proxy like Nginx or Traefik to handle SSL certificates.
4. **Resources**: Define CPU and Memory limits in your `docker-compose.yml`.

---

## 💾 Database Management

### Upgrading from a version with the default `SECRET_KEY`
If you never set `SECRET_KEY`, the upgrade switches you to a generated key. Everyone has to sign in again. Stored AI, SSO,
LDAP and Jira credentials keep working, but they were encrypted with a key that is public, so re-enter them (and rotate
them if others could read your database).

### Manual Migrations
If the database doesn't populate automatically, run:
```bash
docker compose exec backend pdm run migrate
```

### Backup & Restore
```bash
# Backup
docker-compose exec postgres pg_dump -U threatatlas threatatlas > backup.sql

# Restore
docker-compose exec -T postgres psql -U threatatlas -d threatatlas < backup.sql
```

---

## 🛑 Stopping the Application

```bash
# Stop without removing data
docker compose stop

# Stop and remove containers
docker compose down

# Stop and remove ALL data (Cannot be undone)
docker compose down -v
```
