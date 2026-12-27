"""Authentication and authorization dependencies for FastAPI."""

import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from backend.config import get_settings

security = HTTPBearer(auto_error=False)


def create_access_token(subject: str = "jarvis-user", expires_hours: int = 24) -> str:
    """Issue a signed JWT for API/dashboard sessions."""
    settings = get_settings()
    now = datetime.now(timezone.utc)
    payload = {
        "sub": subject,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(hours=expires_hours)).timestamp()),
    }
    return jwt.encode(payload, settings.api_secret_key, algorithm="HS256")


def verify_token(token: str) -> dict:
    """Validate either the configured static API token or a signed JWT."""
    settings = get_settings()
    if settings.jarvis_api_token and secrets.compare_digest(token, settings.jarvis_api_token):
        return {"sub": "api-token-user", "auth_type": "static_token"}
    try:
        return jwt.decode(token, settings.api_secret_key, algorithms=["HS256"])
    except jwt.PyJWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired authentication token",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc


def require_auth(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(security),
) -> dict:
    """FastAPI dependency enforcing Bearer auth when AUTH_ENABLED=true."""
    settings = get_settings()
    if not settings.auth_enabled:
        return {"sub": "anonymous", "auth_type": "disabled"}

    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing Bearer authentication token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return verify_token(credentials.credentials)
