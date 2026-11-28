from fastapi import APIRouter, Depends

from app.core.config import settings
from app.core.dependencies import require_tenant_context
from app.api.v1.endpoints import (
    users, cases, documents, search, email, auth, organizations,
    admin, tags, invitations, risk, notifications, clients, deadlines, ai,
    org_analytics, org_ai_usage, intake, ws_ticket, auth_mfa, auth_sso,
)

# Every route on these routers reads or writes firm data: the caller must belong to an
# organization and must not be a platform admin (see app/core/dependencies.py).
TENANT = [Depends(require_tenant_context)]

api_router_v1 = APIRouter()

# Identity & platform administration (mixed audiences — guarded per endpoint)
api_router_v1.include_router(auth.router, prefix="/auth", tags=["auth"])
api_router_v1.include_router(auth_mfa.router, prefix="/auth", tags=["auth"])
api_router_v1.include_router(auth_sso.router, prefix="/auth", tags=["auth"])
api_router_v1.include_router(users.router, prefix="/users", tags=["users"])
api_router_v1.include_router(admin.router, tags=["admin"])
api_router_v1.include_router(organizations.router, tags=["organizations"])
api_router_v1.include_router(invitations.router, prefix="/invitations", tags=["invitations"])
api_router_v1.include_router(notifications.router, prefix="/notifications", tags=["notifications"])
api_router_v1.include_router(ws_ticket.router, prefix="/ws", tags=["websockets"])
# Email: the inbound webhook is public (HMAC-signed); the config endpoints are tenant-guarded per endpoint.
api_router_v1.include_router(email.router, prefix="/email", tags=["email"])

# Tenant data
api_router_v1.include_router(cases.router, prefix="/cases", tags=["cases"], dependencies=TENANT)
api_router_v1.include_router(documents.router, prefix="/documents", tags=["documents"], dependencies=TENANT)
api_router_v1.include_router(ai.router, prefix="/ai", tags=["ai"], dependencies=TENANT)
api_router_v1.include_router(search.router, prefix="/search", tags=["search"], dependencies=TENANT)
api_router_v1.include_router(intake.router, tags=["intake"], dependencies=TENANT)
api_router_v1.include_router(tags.router, prefix="/tags", tags=["tags"], dependencies=TENANT)
api_router_v1.include_router(risk.router, prefix="/risk", tags=["risk"], dependencies=TENANT)
api_router_v1.include_router(clients.router, prefix="/clients", tags=["clients"], dependencies=TENANT)
api_router_v1.include_router(deadlines.router, prefix="/deadlines", tags=["deadlines"], dependencies=TENANT)
api_router_v1.include_router(org_analytics.router, tags=["org-analytics"], dependencies=TENANT)
api_router_v1.include_router(org_ai_usage.router, tags=["org-ai-usage"], dependencies=TENANT)

if settings.LEGAL_WORKFLOWS_ENABLED:
    from app.api.v1.endpoints import workflows

    api_router_v1.include_router(workflows.router, tags=["workflows"], dependencies=TENANT)

# נט המשפט Connector: lawyer-facing routes use the normal tenant guard; the extension
# authenticates with its own revocable device token (never court credentials) and binds
# the tenant itself, like the public email webhook.
from app.api.v1.endpoints import connector  # noqa: E402

api_router_v1.include_router(connector.user_router, dependencies=TENANT)
api_router_v1.include_router(connector.device_router)
