import os
import sys
import unittest
import uuid
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.database import get_db
from app.main import app
from app.models.user import User
from app.services.firebase_service import FirebaseAuthError


class FakeAsyncSession:
    """In-memory async session stub for auth endpoint tests."""

    def __init__(self):
        self.users: list[User] = []

    def add(self, obj):
        if isinstance(obj, User):
            if not obj.id:
                obj.id = uuid.uuid4()
            if not obj.created_at:
                obj.created_at = datetime.now(timezone.utc)
            if not obj.updated_at:
                obj.updated_at = datetime.now(timezone.utc)
            if obj.is_active is None:
                obj.is_active = True
            self.users.append(obj)

    async def commit(self):
        return None

    async def rollback(self):
        return None

    async def get(self, model, pk):
        if model is User:
            for user in self.users:
                if user.id == pk:
                    return user
        return None

    async def scalar(self, statement):
        compiled = statement.compile()
        params = compiled.params
        where_clause = str(compiled).split("WHERE", 1)[-1]
        if "firebase_uid" in where_clause:
            uid = next(iter(params.values()))
            return next((u for u in self.users if u.firebase_uid == uid), None)
        if "email" in where_clause:
            email = str(next(iter(params.values()))).lower()
            return next((u for u in self.users if u.email.lower() == email), None)
        return None


class FirebaseAuthTests(unittest.TestCase):
    def setUp(self):
        self.fake_db = FakeAsyncSession()

        async def override_get_db():
            yield self.fake_db

        app.dependency_overrides[get_db] = override_get_db
        self._init_patch = patch("app.main.init_db", new=AsyncMock())
        self._close_patch = patch("app.main.close_db", new=AsyncMock())
        self._init_patch.start()
        self._close_patch.start()
        self.client = TestClient(app, raise_server_exceptions=False)
        self.client.__enter__()

    def tearDown(self):
        self.client.__exit__(None, None, None)
        self._init_patch.stop()
        self._close_patch.stop()
        app.dependency_overrides.clear()

    def test_local_register_login_and_me(self):
        reg = self.client.post(
            "/api/auth/register",
            json={
                "name": "Local Farmer",
                "email": "local@example.com",
                "password": "password123",
                "role": "FARMER",
            },
        )
        self.assertEqual(reg.status_code, 201)
        token = reg.json()["access_token"]
        self.assertEqual(reg.json()["user"]["auth_provider"], "local")

        login = self.client.post(
            "/api/auth/login",
            json={"email": "local@example.com", "password": "password123"},
        )
        self.assertEqual(login.status_code, 200)

        me = self.client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(me.status_code, 200)
        self.assertEqual(me.json()["email"], "local@example.com")

    def test_firebase_google_signin_requires_role_selection_and_prevents_duplicates(self):
        claims = {
            "uid": "firebase-uid-123",
            "email": "googleuser@example.com",
            "email_verified": True,
            "name": "Google User",
            "picture": "https://example.com/photo.jpg",
        }
        with patch("app.routers.auth.verify_firebase_token", return_value=claims):
            res1 = self.client.post(
                "/api/auth/firebase",
                json={"id_token": "valid-firebase-token"},
            )
            self.assertEqual(res1.status_code, 200)
            body = res1.json()
            self.assertEqual(body["user"]["email"], "googleuser@example.com")
            self.assertEqual(body["user"]["auth_provider"], "firebase")
            self.assertIsNone(body["user"]["role"])
            self.assertTrue(body["user"]["needs_role_selection"])
            self.assertEqual(body["user"]["profile_image"], "https://example.com/photo.jpg")
            self.assertEqual(len(self.fake_db.users), 1)

            # Reject ADMIN role self-assignment
            admin_attempt = self.client.post(
                "/api/auth/select-role",
                headers={"Authorization": f"Bearer {body['access_token']}"},
                json={"role": "ADMIN"},
            )
            self.assertEqual(admin_attempt.status_code, 400)
            self.assertEqual(admin_attempt.json()["code"], "INVALID_ROLE_SELECTION")

            # Select SCIENTIST role
            role_res = self.client.post(
                "/api/auth/select-role",
                headers={"Authorization": f"Bearer {body['access_token']}"},
                json={"role": "SCIENTIST"},
            )
            self.assertEqual(role_res.status_code, 200)
            self.assertEqual(role_res.json()["user"]["role"], "SCIENTIST")
            self.assertFalse(role_res.json()["user"]["needs_role_selection"])

            # Cannot overwrite role via select-role
            change_attempt = self.client.post(
                "/api/auth/select-role",
                headers={"Authorization": f"Bearer {role_res.json()['access_token']}"},
                json={"role": "FARMER"},
            )
            self.assertEqual(change_attempt.status_code, 409)
            self.assertEqual(change_attempt.json()["code"], "ROLE_ALREADY_ASSIGNED")

            # Subsequent Google login retains SCIENTIST role without duplicate user
            res2 = self.client.post(
                "/api/auth/firebase",
                json={"id_token": "valid-firebase-token"},
            )
            self.assertEqual(res2.status_code, 200)
            self.assertEqual(res2.json()["user"]["id"], body["user"]["id"])
            self.assertEqual(res2.json()["user"]["role"], "SCIENTIST")
            self.assertFalse(res2.json()["user"]["needs_role_selection"])
            self.assertEqual(len(self.fake_db.users), 1)

        local_attempt = self.client.post(
            "/api/auth/login",
            json={"email": "googleuser@example.com", "password": "any-password"},
        )
        self.assertEqual(local_attempt.status_code, 401)

    def test_firebase_select_role_supports_farmer_and_agriculturist(self):
        for idx, role in enumerate(["FARMER", "AGRICULTURIST"], start=1):
            claims = {
                "uid": f"firebase-uid-role-{idx}",
                "email": f"user{idx}@example.com",
                "email_verified": True,
                "name": f"User {idx}",
            }
            with patch("app.routers.auth.verify_firebase_token", return_value=claims):
                res = self.client.post("/api/auth/firebase", json={"id_token": "valid-token"})
                self.assertEqual(res.status_code, 200)
                token = res.json()["access_token"]
                selected = self.client.post(
                    "/api/auth/select-role",
                    headers={"Authorization": f"Bearer {token}"},
                    json={"role": role},
                )
                self.assertEqual(selected.status_code, 200)
                self.assertEqual(selected.json()["user"]["role"], role)

    def test_firebase_requires_explicit_linking_for_existing_local_email(self):
        self.client.post(
            "/api/auth/register",
            json={
                "name": "Existing User",
                "email": "shared@example.com",
                "password": "secret123",
                "role": "FARMER",
            },
        )

        claims = {
            "uid": "firebase-uid-shared",
            "email": "shared@example.com",
            "email_verified": True,
            "name": "Existing User",
            "picture": "https://example.com/pic.jpg",
        }
        with patch("app.routers.auth.verify_firebase_token", return_value=claims):
            conflict = self.client.post(
                "/api/auth/firebase",
                json={"id_token": "valid-firebase-token"},
            )
            self.assertEqual(conflict.status_code, 409)
            self.assertEqual(conflict.json()["code"], "ACCOUNT_LINK_REQUIRED")

            wrong_pw = self.client.post(
                "/api/auth/firebase/link-account",
                json={"id_token": "valid-firebase-token", "password": "wrong-password"},
            )
            self.assertEqual(wrong_pw.status_code, 401)

            linked = self.client.post(
                "/api/auth/firebase/link-account",
                json={"id_token": "valid-firebase-token", "password": "secret123"},
            )
            self.assertEqual(linked.status_code, 200)
            self.assertEqual(linked.json()["user"]["auth_provider"], "both")
            self.assertEqual(len(self.fake_db.users), 1)

    def test_protected_route_accepts_firebase_id_token_directly(self):
        claims = {
            "uid": "firebase-uid-direct",
            "email": "direct@example.com",
            "email_verified": True,
            "name": "Direct User",
        }
        with patch("app.routers.auth.verify_firebase_token", return_value=claims):
            self.client.post("/api/auth/firebase", json={"id_token": "valid-firebase-token"})

        with patch("app.services.auth_service.verify_firebase_token", return_value=claims):
            me = self.client.get("/api/auth/me", headers={"Authorization": "Bearer valid-firebase-token"})
            self.assertEqual(me.status_code, 200)
            self.assertEqual(me.json()["email"], "direct@example.com")

    def test_invalid_firebase_token_rejected(self):
        with patch(
            "app.routers.auth.verify_firebase_token",
            side_effect=FirebaseAuthError("Invalid token"),
        ):
            res = self.client.post("/api/auth/firebase", json={"id_token": "bad-token"})
            self.assertEqual(res.status_code, 401)
            self.assertEqual(res.json()["code"], "FIREBASE_TOKEN_INVALID")


if __name__ == "__main__":
    unittest.main()
