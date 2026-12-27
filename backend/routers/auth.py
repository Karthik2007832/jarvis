"""Authentication endpoints for exchanging an API token for a short-lived JWT."""

import secrets

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from backend.auth import create_access_token, require_auth
from backend.config import get_settings

router = APIRouter(prefix="/api/auth", tags=["auth"])


class TokenExchangeRequest(BaseModel):
    api_token: str = Field(..., min_length=1)


class TokenExchangeResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int = 86400


@router.post("/token", response_model=TokenExchangeResponse)
def exchange_api_token_for_jwt(payload: TokenExchangeRequest):
    """Validate the configured JARVIS_API_TOKEN and issue a signed 24h JWT."""
    settings = get_settings()
    if not settings.jarvis_api_token or not secrets.compare_digest(
        payload.api_token.strip(), settings.jarvis_api_token
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid API token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    jwt_token = create_access_token(subject="jarvis-dashboard", expires_hours=24)
    return TokenExchangeResponse(access_token=jwt_token, token_type="bearer", expires_in=86400)


@router.get("/verify")
def verify_current_session(user: dict = Depends(require_auth)):
    """Confirm the caller's Bearer token is valid."""
    return {"authenticated": True, "subject": user.get("sub"), "auth_type": user.get("auth_type", "jwt")}
