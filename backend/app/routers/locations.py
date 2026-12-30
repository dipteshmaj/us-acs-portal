"""Export access gate stub for standalone open-source federal reproduction."""

import os
from fastapi import HTTPException, Request


def require_export_access(request: Request) -> None:
    """Enforce optional allow-list header when US_REQUIRE_AUTH=true (default: open for local replay)."""
    if os.environ.get("US_REQUIRE_AUTH", "false").lower() == "true":
        allowed = {
            e.strip().lower()
            for e in os.environ.get("US_ALLOWED_USERS", "").split(",")
            if e.strip()
        }
        user = (request.headers.get("x-user-email") or "").strip().lower()
        if not user or user not in allowed:
            raise HTTPException(status_code=403, detail="Export requires allow-listed access")
