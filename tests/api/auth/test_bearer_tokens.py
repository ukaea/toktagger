"""Personal tokens: management through a browser session, use as a Bearer token."""

import hashlib
import time
from datetime import datetime

import pytest
from bson import ObjectId
from pydantic import ValidationError

from tests.db_definitions import (
    ANNOTATION_1,
    PROJECT_3,
    USER_ADMIN_ID,
    USER_ALICE_ID,
    USER_BOB_ID,
)
from tests.identity import get_auth_token, session_headers
from toktagger.api import config
from toktagger.api.routers.auth import router as auth_router
from toktagger.api.schemas.auth import BearerTokenCreate


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def _create(
    client,
    user_id: str = USER_ALICE_ID,
    name: str = "laptop",
    scope: list[str] | None = None,
    purpose: str = "api",
    expires_in_days: int = 30,
) -> dict:
    response = await client.post(
        "/users/me/tokens",
        json={
            "name": name,
            "scope": ["read", "create", "update", "delete"] if scope is None else scope,
            "purpose": purpose,
            "expires_in_days": expires_in_days,
        },
        headers=session_headers(get_auth_token(user_id)),
    )
    assert response.status_code == 201, response.text
    return response.json()


@pytest.mark.asyncio
async def test_created_token_authenticates_as_its_owner(
    unauthenticated_api_client, setup_db_auth
):
    client = unauthenticated_api_client
    created = await _create(client)
    assert created["token"].startswith("tt_")
    assert created["hint"] == created["token"][-4:]
    assert created["purpose"] == "api"

    response = await client.get("/auth/me", headers=_bearer(created["token"]))
    assert response.status_code == 200
    assert response.json()["username"] == "alice"


@pytest.mark.asyncio
async def test_list_hides_the_token_and_other_users_tokens(
    unauthenticated_api_client, setup_db_auth
):
    client = unauthenticated_api_client
    created = await _create(client)
    await _create(client, user_id=USER_BOB_ID)

    response = await client.get(
        "/users/me/tokens", headers=session_headers(get_auth_token(USER_ALICE_ID))
    )
    assert response.status_code == 200
    tokens = response.json()
    assert [token["_id"] for token in tokens] == [created["_id"]]
    assert "token" not in tokens[0]
    assert "token_hash" not in tokens[0]


@pytest.mark.asyncio
async def test_only_the_hash_is_stored(
    unauthenticated_api_client, setup_db_auth, db_client
):
    created = await _create(unauthenticated_api_client)
    stored = await db_client.db["bearer_tokens"].find({}).to_list()
    assert len(stored) == 1
    assert created["token"] not in stored[0].values()
    assert (
        stored[0]["token_hash"] == hashlib.sha256(created["token"].encode()).hexdigest()
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("purpose", ["api", "mcp"])
async def test_revoked_token_is_rejected(
    unauthenticated_api_client, setup_db_auth, purpose
):
    client = unauthenticated_api_client
    created = await _create(client, purpose=purpose)
    response = await client.get(
        f"/users/{USER_ALICE_ID}", headers=_bearer(created["token"])
    )
    assert response.status_code == 200

    response = await client.delete(
        f"/users/me/tokens/{created['_id']}",
        headers=session_headers(get_auth_token(USER_ALICE_ID)),
    )
    assert response.status_code == 204

    response = await client.get(
        f"/users/{USER_ALICE_ID}", headers=_bearer(created["token"])
    )
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_cannot_revoke_another_users_token(
    unauthenticated_api_client, setup_db_auth
):
    client = unauthenticated_api_client
    created = await _create(client)

    response = await client.delete(
        f"/users/me/tokens/{created['_id']}",
        headers=session_headers(get_auth_token(USER_BOB_ID)),
    )
    assert response.status_code == 404

    response = await client.get("/auth/me", headers=_bearer(created["token"]))
    assert response.status_code == 200


@pytest.mark.asyncio
@pytest.mark.parametrize("purpose", ["api", "mcp"])
async def test_expired_token_is_rejected(
    unauthenticated_api_client, setup_db_auth, db_client, purpose
):
    client = unauthenticated_api_client
    created = await _create(client, purpose=purpose)
    await db_client.db["bearer_tokens"].update_many(
        {}, {"$set": {"created_at": time.time() - 100, "expires_at": time.time() - 1}}
    )

    response = await client.get(
        f"/users/{USER_ALICE_ID}", headers=_bearer(created["token"])
    )
    assert response.status_code == 401
    assert await db_client.db["bearer_tokens"].count_documents({}) == 0


@pytest.mark.asyncio
async def test_unknown_token_is_rejected(unauthenticated_api_client, setup_db_auth):
    response = await unauthenticated_api_client.get(
        "/auth/me", headers=_bearer("tt_not-a-real-token")
    )
    assert response.status_code == 401


@pytest.mark.asyncio
@pytest.mark.parametrize("purpose", ["api", "mcp"])
async def test_token_of_deactivated_user_is_rejected(
    unauthenticated_api_client, setup_db_auth, purpose
):
    client = unauthenticated_api_client
    created = await _create(client, purpose=purpose)

    response = await client.put(
        f"/users/{setup_db_auth['alice_id']}",
        json={"is_active": False},
        headers=session_headers(get_auth_token(USER_ADMIN_ID)),
    )
    assert response.status_code == 200

    response = await client.get(
        f"/users/{USER_ALICE_ID}", headers=_bearer(created["token"])
    )
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_deleting_a_user_removes_their_tokens(
    unauthenticated_api_client, setup_db_auth, db_client
):
    client = unauthenticated_api_client
    await _create(client)
    assert await db_client.db["bearer_tokens"].count_documents({}) == 1

    response = await client.delete(
        f"/users/{setup_db_auth['alice_id']}",
        headers=session_headers(get_auth_token(USER_ADMIN_ID)),
    )
    assert response.status_code == 200
    assert await db_client.db["bearer_tokens"].count_documents({}) == 0


@pytest.mark.asyncio
async def test_api_token_cannot_manage_tokens(
    unauthenticated_api_client, setup_db_auth
):
    client = unauthenticated_api_client
    created = await _create(client)
    headers = _bearer(created["token"])

    assert (await client.get("/users/me/tokens", headers=headers)).status_code == 403
    response = await client.post(
        "/users/me/tokens", json={"name": "more", "scope": ["read"]}, headers=headers
    )
    assert response.status_code == 403
    response = await client.delete(
        f"/users/me/tokens/{created['_id']}", headers=headers
    )
    assert response.status_code == 403


@pytest.mark.asyncio
@pytest.mark.parametrize("purpose", [None, "api", "mcp"])
async def test_list_filters_by_purpose(
    unauthenticated_api_client, setup_db_auth, purpose
):
    client = unauthenticated_api_client
    created = [await _create(client, purpose=value) for value in ("api", "mcp")]
    assert all(
        token["scope"] == ["read", "create", "update", "delete"] for token in created
    )
    await _create(client, user_id=USER_BOB_ID, purpose="mcp")
    response = await client.get(
        "/users/me/tokens",
        params={} if purpose is None else {"purpose": purpose},
        headers=session_headers(get_auth_token(USER_ALICE_ID)),
    )
    assert response.status_code == 200
    assert {token["_id"] for token in response.json()} == {
        token["_id"]
        for token in created
        if purpose is None or token["purpose"] == purpose
    }
    assert all(
        token["scope"] == ["read", "create", "update", "delete"]
        for token in response.json()
    )
    assert all(
        "token" not in token and "token_hash" not in token for token in response.json()
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["get", "post"])
async def test_invalid_purpose_is_rejected(
    unauthenticated_api_client, setup_db_auth, method
):
    client = unauthenticated_api_client
    headers = session_headers(get_auth_token(USER_ALICE_ID))
    if method == "get":
        response = await client.get("/users/me/tokens?purpose=invalid", headers=headers)
    else:
        response = await client.post(
            "/users/me/tokens",
            json={"name": "invalid", "purpose": "invalid", "scope": ["read"]},
            headers=headers,
        )
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_mcp_token_authentication_and_revocation(
    unauthenticated_api_client, setup_db_auth
):
    client = unauthenticated_api_client
    created = await _create(client, purpose="mcp")
    assert created["purpose"] == "mcp"
    assert created["token"].startswith("tt_mcp_")
    response = await client.get(
        f"/users/{USER_ALICE_ID}", headers=_bearer(created["token"])
    )
    assert response.status_code == 200
    assert response.json()["username"] == "alice"
    response = await client.get("/auth/me", headers=_bearer(created["token"]))
    assert response.status_code == 401
    response = await client.delete(
        f"/users/me/tokens/{created['_id']}",
        headers=session_headers(get_auth_token(USER_ALICE_ID)),
    )
    assert response.status_code == 204
    response = await client.get(
        f"/users/{USER_ALICE_ID}", headers=_bearer(created["token"])
    )
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_mcp_token_cannot_manage_tokens(
    unauthenticated_api_client, setup_db_auth
):
    client = unauthenticated_api_client
    created = await _create(client, purpose="mcp")
    headers = _bearer(created["token"])

    assert (await client.get("/users/me/tokens", headers=headers)).status_code == 401
    response = await client.post(
        "/users/me/tokens",
        json={"name": "more", "purpose": "mcp", "scope": ["read"]},
        headers=headers,
    )
    assert response.status_code == 401
    response = await client.delete(
        f"/users/me/tokens/{created['_id']}", headers=headers
    )
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_mcp_token_cannot_access_untagged_operation(
    unauthenticated_api_client, setup_db_auth
):
    client = unauthenticated_api_client
    created = await _create(client, user_id=USER_ADMIN_ID, purpose="mcp")
    headers = {**_bearer(created["token"])}
    response = await client.get(f"/users/{USER_ALICE_ID}", headers=headers)
    assert response.status_code == 200

    response = await client.put(
        f"/users/{USER_ALICE_ID}", json={"is_active": False}, headers=headers
    )
    assert response.status_code == 401

    response = await client.delete(
        f"/projects/{setup_db_auth['project_id']}", headers=headers
    )
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_mcp_access_uses_stored_purpose_not_prefix(
    unauthenticated_api_client, setup_db_auth, db_client
):
    client = unauthenticated_api_client
    created = await _create(client, purpose="api")
    await db_client.db["bearer_tokens"].update_many({}, {"$set": {"purpose": "mcp"}})
    headers = _bearer(created["token"])
    response = await client.get(f"/users/{USER_ALICE_ID}", headers=headers)
    assert response.status_code == 200
    response = await client.get("/auth/me", headers=headers)
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_lifetime_above_maximum_is_rejected(
    unauthenticated_api_client, setup_db_auth
):
    max_days = config.settings.auth.api_token_max_lifetime_days
    response = await unauthenticated_api_client.post(
        "/users/me/tokens",
        json={"name": "laptop", "expires_in_days": max_days + 1, "scope": ["read"]},
        headers=session_headers(get_auth_token(USER_ALICE_ID)),
    )
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_lifetime_at_maximum_is_accepted(
    unauthenticated_api_client, setup_db_auth
):
    max_days = config.settings.auth.api_token_max_lifetime_days
    before = time.time()
    created = await _create(unauthenticated_api_client, expires_in_days=max_days)
    expires_at = datetime.fromisoformat(created["expires_at"]).timestamp()
    assert expires_at == pytest.approx(before + max_days * 24 * 60 * 60, abs=60)


def test_default_max_lifetime_is_365_days(monkeypatch):
    default = type(config.settings.auth).model_fields["api_token_max_lifetime_days"]
    assert default.default == 365
    monkeypatch.setattr(config.settings.auth, "api_token_max_lifetime_days", 365)
    assert (
        BearerTokenCreate(
            name="laptop", scope=["read"], expires_in_days=365
        ).expires_in_days
        == 365
    )
    with pytest.raises(ValidationError, match="at most 365 days"):
        BearerTokenCreate(name="laptop", scope=["read"], expires_in_days=366)


def test_create_schema_follows_configured_max_lifetime(monkeypatch):
    monkeypatch.setattr(config.settings.auth, "api_token_max_lifetime_days", 7)
    assert (
        BearerTokenCreate(
            name="laptop", scope=["read"], expires_in_days=7
        ).expires_in_days
        == 7
    )
    with pytest.raises(ValidationError, match="at most 7 days"):
        BearerTokenCreate(name="laptop", scope=["read"], expires_in_days=8)


@pytest.mark.parametrize("expires_in_days", [0, -1])
def test_create_schema_rejects_non_positive_lifetime(expires_in_days: int):
    with pytest.raises(ValidationError):
        BearerTokenCreate(
            name="laptop", scope=["read"], expires_in_days=expires_in_days
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("purpose", ["api", "mcp"])
async def test_bearer_token_follows_project_membership(
    unauthenticated_api_client, setup_db_auth, purpose
):
    created = await _create(unauthenticated_api_client, purpose=purpose)
    response = await unauthenticated_api_client.get(
        f"/projects/{setup_db_auth['project_id']}/samples",
        headers=_bearer(created["token"]),
    )
    assert response.status_code == 403


@pytest.mark.asyncio
@pytest.mark.parametrize("scope_body", [{}, {"scope": []}, {"scope": ["write"]}])
async def test_create_requires_valid_scope(
    unauthenticated_api_client, setup_db_auth, scope_body
):
    response = await unauthenticated_api_client.post(
        "/users/me/tokens",
        json={"name": "laptop", **scope_body},
        headers=session_headers(get_auth_token(USER_ALICE_ID)),
    )
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"][:2] == ["body", "scope"]


@pytest.mark.asyncio
async def test_read_and_create_scope_allow_only_matching_operations(
    unauthenticated_api_client, setup_db_auth
):
    client = unauthenticated_api_client
    token = await _create(client, user_id=USER_ADMIN_ID, scope=["read", "create"])
    headers = _bearer(token["token"])
    project_url = f"/projects/{setup_db_auth['project_id']}"

    response = await client.post(
        f"{project_url}/samples/next", json=[], headers=headers
    )
    assert response.status_code == 200
    assert response.json()["_id"] == setup_db_auth["sample_id"]

    response = await client.post(
        "/projects", json=PROJECT_3.model_dump(mode="json"), headers=headers
    )
    assert response.status_code == 200

    response = await client.delete(project_url, headers=headers)
    assert response.status_code == 403
    assert "scope" in response.json()["detail"]
    assert (await client.get(project_url, headers=headers)).status_code == 200


@pytest.mark.asyncio
@pytest.mark.parametrize("purpose", ["api", "mcp"])
@pytest.mark.parametrize(
    ("scope", "expected_status"),
    [
        pytest.param(["update", "delete"], 403, id="missing-create"),
        pytest.param(["create", "delete"], 403, id="missing-update"),
        pytest.param(["create", "update"], 403, id="missing-delete"),
        pytest.param(["create", "update", "delete"], 200, id="all-required"),
    ],
)
async def test_annotation_save_requires_every_operation_scope(
    unauthenticated_api_client, setup_db_auth, purpose, scope, expected_status
):
    client = unauthenticated_api_client
    token = await _create(client, user_id=USER_ADMIN_ID, purpose=purpose, scope=scope)
    headers = _bearer(token["token"])
    project_id, sample_id = setup_db_auth["project_id"], setup_db_auth["sample_id"]
    url = f"/projects/{project_id}/samples/{sample_id}/annotations"

    response = await client.put(
        url, json=[ANNOTATION_1.model_dump(mode="json")], headers=headers
    )
    assert response.status_code == expected_status
    if expected_status == 403:
        assert "scope" in response.json()["detail"]
    else:
        assert len(response.json()) == 1

    session = session_headers(get_auth_token(USER_ADMIN_ID))
    saved = await client.get(url, headers=session)
    assert saved.status_code == 200
    assert len(saved.json()) == (1 if expected_status == 200 else 0)

    # Write grants do not imply read.
    response = await client.get(url, headers=headers)
    assert response.status_code == 403
    assert "scope" in response.json()["detail"]


@pytest.mark.asyncio
async def test_legacy_token_cannot_authenticate_or_break_listing(
    unauthenticated_api_client, setup_db_auth, db_client
):
    client = unauthenticated_api_client
    legacy = "tt_api_legacy"
    now = time.time()
    await db_client.db["bearer_tokens"].insert_one(
        dict(
            user_id=ObjectId(USER_ALICE_ID),
            purpose="api",
            name="legacy",
            hint="gacy",
            token_hash=hashlib.sha256(legacy.encode()).hexdigest(),
            created_at=now,
            expires_at=now + 3600,
        )
    )
    current = await _create(client)

    response = await client.get("/auth/me", headers=_bearer(legacy))
    assert response.status_code == 401
    response = await client.get(
        "/users/me/tokens", headers=session_headers(get_auth_token(USER_ALICE_ID))
    )
    assert response.status_code == 200
    assert [token["_id"] for token in response.json()] == [current["_id"]]


@pytest.mark.asyncio
async def test_missing_operation_tags_deny_personal_token(
    unauthenticated_api_client, setup_db_auth, monkeypatch
):
    client = unauthenticated_api_client
    token = await _create(client)
    route = next(route for route in auth_router.routes if route.path == "/auth/me")
    monkeypatch.setattr(route, "tags", [])

    response = await client.get("/auth/me", headers=_bearer(token["token"]))
    assert response.status_code == 403
    assert "scope" in response.json()["detail"]


@pytest.mark.asyncio
async def test_documented_api_operations_declare_required_scopes(
    unauthenticated_api_client,
):
    response = await unauthenticated_api_client.get("/openapi.json")
    assert response.status_code == 200
    paths = response.json()["paths"]
    assert "/projects" in paths
    for path, operations in paths.items():
        for method, operation in operations.items():
            tags = [
                tag
                for tag in operation.get("tags", [])
                if tag in {"read", "create", "update", "delete"}
            ]
            assert tags, f"{method.upper()} {path} has no operation tags"
            assert len(tags) == len(set(tags)), f"{method.upper()} {path}: {tags}"
