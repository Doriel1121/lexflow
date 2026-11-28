from fastapi import APIRouter, Depends

from app.core.config import settings
from app.core.dependencies import get_current_active_user
from app.core.security import create_ws_ticket
from app.db.models.user import User

router = APIRouter()


@router.post("/ticket")
async def issue_ws_ticket(current_user: User = Depends(get_current_active_user)):
    """Short-lived ticket for opening the notifications WebSocket, so the long-lived
    access token never appears in a URL (and therefore never in proxy/access logs)."""
    return {"ticket": create_ws_ticket(current_user), "expires_in": settings.WS_TICKET_TTL_SECONDS}
