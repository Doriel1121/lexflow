"""
Integration tests for multi-tenant organization isolation (KAN-12, KAN-13)
"""
import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession
from app.db.models.user import User, UserRole
from app.db.models.organization import Organization
from app.db.models.case import Case, CaseStatus
from app.core.security import create_access_token


async def test_user_without_org_is_rejected_from_tenant_data(client: AsyncClient, make_user):
    """Org-less users no longer have an 'independent' data scope: tenant routes reject them."""
    from tests.conftest import auth_headers

    solo = await make_user(None, UserRole.LAWYER)
    response = await client.get("/v1/cases/", headers=auth_headers(solo))
    assert response.status_code == 403


async def test_org_user_sees_only_org_data(client: AsyncClient, db_session: AsyncSession, make_org, make_user):
    from tests.conftest import auth_headers

    org1, org2 = await make_org("Firm A"), await make_org("Firm B")
    user1, user2 = await make_user(org1), await make_user(org2)
    db_session.add_all([
        Case(title="Case Org1", created_by_user_id=user1.id, organization_id=org1.id, status=CaseStatus.OPEN),
        Case(title="Case Org2", created_by_user_id=user2.id, organization_id=org2.id, status=CaseStatus.OPEN),
    ])
    await db_session.flush()

    response = await client.get("/v1/cases/", headers=auth_headers(user1))
    assert response.status_code == 200
    cases = response.json()
    assert [c["title"] for c in cases] == ["Case Org1"]


async def test_cross_org_access_prevented(client: AsyncClient, db_session: AsyncSession, make_org, make_user):
    from tests.conftest import auth_headers

    org1, org2 = await make_org("Firm A"), await make_org("Firm B")
    user1, user2 = await make_user(org1), await make_user(org2)
    case_org2 = Case(title="Case Org2", created_by_user_id=user2.id, organization_id=org2.id, status=CaseStatus.OPEN)
    db_session.add(case_org2)
    await db_session.flush()

    response = await client.get(f"/v1/cases/{case_org2.id}", headers=auth_headers(user1))
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_jwt_includes_org_id():
    """Test that JWT tokens include org_id"""
    token_data = {
        "email": "test@example.com",
        "user_id": 1,
        "org_id": 123,
        "role": "LAWYER"
    }
    token = create_access_token(token_data)
    
    from app.core.security import decode_access_token
    decoded = decode_access_token(token)
    
    assert decoded["email"] == "test@example.com"
    assert decoded["user_id"] == 1
    assert decoded["org_id"] == 123
    assert decoded["role"] == "LAWYER"
