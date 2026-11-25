"""Fake token authentication.

The identity service (which we don't have here) issues each caller a
token carrying their user ID and role. We fake it with a plain-text
token of the form::

    Authorization: Bearer <user_id>:<role>

for example ``Bearer office-harbor:provider_office``.

Two things keep this honest despite being fake:

1. The user ID must exist in the database. A token for a made-up user
   is rejected, so you can't invent a caller.
2. The role in the token must match the role stored for that user.
   A provider office can't promote itself to admin by editing the
   token, because the stored role wins.

What it does NOT do: prove the caller is who they claim to be. The
token is plain text and every seeded token is printed in the README,
so anyone holding ``Bearer admin-1:admin`` *is* the admin. That is
fine for the challenge (the spec mandates fake tokens), and a
ship-blocker anywhere else. Before any non-challenge deployment,
replace this with signed JWTs (HMAC secret from the environment,
``exp``/``sub``/``role`` claims verified server-side) or opaque
tokens stored hashed server-side — and delete the seeded tokens.
There is no sign-up or login endpoint, by design (see the challenge
README). Every seeded user and their token is listed in the README.
"""

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from .database import get_session
from .models import User

ROLES = ("member", "provider_office", "reviewer", "admin")

_bearer = HTTPBearer(auto_error=False)


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    session: Session = Depends(get_session),
) -> User:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing bearer token. Send: Authorization: Bearer <user_id>:<role>",
        )
    token = credentials.credentials
    try:
        user_id, role = token.split(":", 1)
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Malformed token. Expected format: <user_id>:<role>",
        )
    user = session.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Unknown user in token")
    if role not in ROLES or user.role != role:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token role does not match the user",
        )
    return user


def require_role(*roles: str):
    """Dependency factory: only callers with one of these roles pass."""

    def _check(user: User = Depends(get_current_user)) -> User:
        if user.role not in roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Role '{user.role}' may not perform this action (needs one of: {', '.join(roles)})",
            )
        return user

    return _check
