import pytest
from httpx import AsyncClient
from app.db.models.user import User as DBUser, UserRole
from app.core.security import get_password_hash, decode_access_token


@pytest.mark.asyncio
async def test_password_login_returns_token_with_role(client, db_session):
    # prepare a user with a known role
    user = DBUser(
        email="jane.doe@example.com",
        hashed_password=get_password_hash("secret"),
        full_name="Jane Doe",
        role=UserRole.LAWYER,
        is_active=True,
    )
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)

    response = await client.post(
        "/v1/auth/login",
        data={"username": "jane.doe@example.com", "password": "secret"},
    )
    assert response.status_code == 200
    body = response.json()
    assert "access_token" in body
    token = body["access_token"]

    payload = decode_access_token(token)
    assert payload is not None
    assert payload.get("email") == "jane.doe@example.com"
    assert payload.get("role") == user.role.value
    assert payload.get("user_id") == user.id


# Dev-login being disabled by default is covered in tests/test_security_regressions.py.
