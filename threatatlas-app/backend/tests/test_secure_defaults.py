"""A fresh install must not run on credentials that are published in this repo."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.ai import encryption
from app.auth import secrets as auth_secrets
from app.auth.password import verify_password
from app.config import PUBLIC_DEFAULT_KEY, Settings, load_or_create_secret_key, settings
from app.models.user import DEFAULT_ADMIN_PASSWORD_HASH
from tests.conftest import _create_user, make_auth_headers
from tests.test_mcp_server import call_tool, tool_error_text


def test_public_or_empty_key_is_replaced(tmp_path, monkeypatch):
    monkeypatch.setattr("app.config.SECRET_KEY_FILE", tmp_path / "data" / "secret_key")
    keys = {Settings(secret_key=value).secret_key for value in ("", PUBLIC_DEFAULT_KEY)}
    assert len(keys) == 1 and len(keys.pop()) == 64  # random, and stable across starts
    assert (tmp_path / "data" / "secret_key").stat().st_mode & 0o077 == 0
    assert Settings(secret_key="my-own-key").secret_key == "my-own-key"
    assert settings.secret_key != PUBLIC_DEFAULT_KEY


def test_damaged_key_file_stops_startup(tmp_path):
    (tmp_path / "secret_key").write_text("")
    with pytest.raises(ValueError, match="valid key"):
        load_or_create_secret_key(tmp_path / "secret_key")


def test_secrets_stored_under_the_old_default_still_decrypt():
    old = auth_secrets._fernet_for(PUBLIC_DEFAULT_KEY).encrypt(b"oidc").decode()
    assert auth_secrets.decrypt_secret(old) == "oidc"
    assert encryption.decrypt_api_key(encryption._get_fernet(PUBLIC_DEFAULT_KEY).encrypt(b"sk-1")) == "sk-1"
    # New secrets are not readable with the public key.
    with pytest.raises(Exception):
        auth_secrets._fernet_for(PUBLIC_DEFAULT_KEY).decrypt(auth_secrets.encrypt_secret("x"))


def test_default_password_must_be_changed_first(client: TestClient, db: Session):
    assert verify_password("Admin@1234", DEFAULT_ADMIN_PASSWORD_HASH)
    admin = _create_user(db, "root@example.com", role="admin")
    admin.hashed_password = DEFAULT_ADMIN_PASSWORD_HASH
    db.flush()
    headers = make_auth_headers(admin)

    assert client.get("/api/auth/me", headers=headers).json()["must_change_password"] is True
    assert client.get("/api/products", headers=headers).status_code == 403
    assert client.post("/api/api-tokens", headers=headers, json={"name": "x"}).status_code == 403
    assert "default password" in tool_error_text(call_tool(client, headers, "list_products", {}))

    change = lambda new: client.put(
        "/api/users/me/password", headers=headers, json={"current_password": "Admin@1234", "new_password": new})
    assert change("Admin@1234").status_code == 422
    assert change("Better@5678").status_code == 200
    assert client.get("/api/auth/me", headers=headers).json()["must_change_password"] is False
    assert client.get("/api/products", headers=headers).status_code == 200
