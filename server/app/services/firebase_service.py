import json
import logging
import os
from functools import lru_cache
from typing import Any

import firebase_admin
from firebase_admin import auth as firebase_auth
from firebase_admin import credentials
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token as google_id_token

from app.config import settings

logger = logging.getLogger("agridiag.firebase")
_google_request = google_requests.Request()


class FirebaseAuthError(Exception):
    """Raised when Firebase ID token verification fails."""


def _has_service_account_credentials() -> bool:
    return bool(
        (settings.FIREBASE_CREDENTIALS_PATH and os.path.exists(settings.FIREBASE_CREDENTIALS_PATH))
        or settings.FIREBASE_SERVICE_ACCOUNT_JSON
    )


@lru_cache(maxsize=1)
def get_firebase_app() -> firebase_admin.App:
    """Initialize and cache the Firebase Admin SDK app when service account credentials exist."""
    try:
        return firebase_admin.get_app()
    except ValueError:
        pass

    cred = None
    if settings.FIREBASE_CREDENTIALS_PATH and os.path.exists(settings.FIREBASE_CREDENTIALS_PATH):
        cred = credentials.Certificate(settings.FIREBASE_CREDENTIALS_PATH)
    elif settings.FIREBASE_SERVICE_ACCOUNT_JSON:
        cred = credentials.Certificate(json.loads(settings.FIREBASE_SERVICE_ACCOUNT_JSON))

    if cred is None:
        raise FirebaseAuthError("No Firebase service account credentials configured.")

    options = {"projectId": settings.FIREBASE_PROJECT_ID} if settings.FIREBASE_PROJECT_ID else None
    return firebase_admin.initialize_app(cred, options=options)


def verify_firebase_token(id_token: str) -> dict[str, Any]:
    """Verify a Firebase ID token and return its decoded claims."""
    if not id_token or not id_token.strip():
        raise FirebaseAuthError("Missing Firebase ID token.")

    try:
        if _has_service_account_credentials():
            app = get_firebase_app()
            return firebase_auth.verify_id_token(id_token, app=app, clock_skew_seconds=10)

        if not settings.FIREBASE_PROJECT_ID:
            raise FirebaseAuthError(
                "Firebase is not configured. Set FIREBASE_PROJECT_ID or FIREBASE_CREDENTIALS_PATH."
            )

        decoded = google_id_token.verify_firebase_token(
            id_token,
            _google_request,
            audience=settings.FIREBASE_PROJECT_ID,
            clock_skew_in_seconds=10,
        )
        if not decoded.get("uid"):
            decoded["uid"] = decoded.get("user_id") or decoded.get("sub")
        return decoded
    except FirebaseAuthError:
        raise
    except Exception as exc:
        logger.warning("Firebase ID token verification failed: %s: %s", type(exc).__name__, exc)
        raise FirebaseAuthError("Invalid or expired Firebase ID token.") from exc
