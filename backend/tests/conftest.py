import os
import uuid

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app

PASSWORD = "Str0ng-Passw0rd"


# Set SCP_TEST_DATABASE_URL=postgresql+psycopg://... to run the server side of the suite on PostgreSQL.
PG_URL = os.environ.get("SCP_TEST_DATABASE_URL")


def make_settings(tmp_path, name="cloud", **kw) -> Settings:
    url = f"sqlite:///{tmp_path}/{name}.db"
    if PG_URL and name == "cloud":
        from app.core.db import Base, make_engine

        url = PG_URL
        engine = make_engine(url)
        Base.metadata.drop_all(engine)
        engine.dispose()
    return Settings(
        environment="test",
        database_url=url,
        storage_dir=str(tmp_path / f"{name}-files"),
        secret_key="test-secret-key-0123456789",
        login_rate_limit_per_minute=1000,
        **kw,
    )


@pytest.fixture
def app(tmp_path):
    return create_app(make_settings(tmp_path))


@pytest.fixture
def client(app):
    with TestClient(app) as c:
        yield c


class Account:
    def __init__(self, client, data):
        self.client = client
        self.token = data["access_token"]
        self.refresh_token = data["refresh_token"]
        self.workspace_id = data.get("workspace_id") or data["workspaces"][0]["workspace_id"]
        self.tenant_id = data.get("tenant_id") or data["workspaces"][0]["tenant_id"]
        self.user_id = data["user_id"]

    @property
    def headers(self):
        return {"Authorization": f"Bearer {self.token}", "X-Workspace-Id": self.workspace_id}

    def get(self, path, **kw):
        return self.client.get(path, headers={**self.headers, **kw.pop("headers", {})}, **kw)

    def post(self, path, **kw):
        return self.client.post(path, headers={**self.headers, **kw.pop("headers", {})}, **kw)

    def patch(self, path, **kw):
        return self.client.patch(path, headers={**self.headers, **kw.pop("headers", {})}, **kw)

    def delete(self, path, **kw):
        return self.client.delete(path, headers={**self.headers, **kw.pop("headers", {})}, **kw)


def register(client, email=None, account_type="school", org="Shree Vidyalaya") -> Account:
    email = email or f"user{uuid.uuid4().hex[:8]}@example.com"
    r = client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": PASSWORD,
            "full_name": "Test User",
            "account_type": account_type,
            "organization_name": org,
        },
    )
    assert r.status_code == 201, r.text
    return Account(client, r.json())


def login_member(client, owner: Account, role: str, school_ids=None) -> Account:
    """Register a second user and add them to owner's workspace with a role."""
    email = f"{role}{uuid.uuid4().hex[:6]}@example.com"
    register(client, email=email)
    r = owner.post("/api/v1/members", json={"email": email, "role": role, "school_ids": school_ids})
    assert r.status_code == 201, r.text
    r = client.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD})
    assert r.status_code == 200, r.text
    data = r.json()
    acc = Account(client, data)
    acc.workspace_id = owner.workspace_id
    acc.tenant_id = owner.tenant_id
    return acc


@pytest.fixture
def owner(client):
    return register(client)
