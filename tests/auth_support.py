"""Synthetic Supabase Auth HTTP responses for offline tests only."""

import json
from uuid import uuid4

import httpx

from ghost import auth


class OfflineAuth:
    def __init__(self, monkeypatch):
        monkeypatch.delenv("GHOST_HISTORY_ENABLED", raising=False)
        monkeypatch.setenv("SUPABASE_URL", "https://offline.supabase.co")
        monkeypatch.setenv("SUPABASE_KEY", "sb_publishable_offline")
        self.claims = []
        self.calls = []
        self.users = {}
        self.status = {}
        self.signup_session = False
        monkeypatch.setattr(auth, "_http", lambda: httpx.Client(
            transport=httpx.MockTransport(self.handle), follow_redirects=False,
        ))

    def handle(self, request):
        action = request.url.path.split("/")[-1]
        self.calls.append(action)
        assert request.headers["apikey"] == "sb_publishable_offline"
        assert request.url.host == "offline.supabase.co"
        if action in self.status:
            return httpx.Response(self.status[action], json={"message": "private-failure-detail"})
        if action in ("signup", "token"):
            uid = str(uuid4())
            user = dict(id=uid, aud="authenticated", role="authenticated", is_anonymous=False,
                        app_metadata={}, user_metadata={}, email="user@example.org",
                        email_confirmed_at="2026-01-01T00:00:00Z", created_at="2026-01-01T00:00:00Z")
            if action == "signup" and not self.signup_session:
                return httpx.Response(200, json=user)
            token = "offline-access-" + uid
            self.users[token] = user
            return httpx.Response(200, json=dict(access_token=token, refresh_token="offline-refresh",
                                                expires_in=3600, token_type="bearer", user=user))
        token = request.headers["authorization"].removeprefix("Bearer ")
        if action == "ghost_assignments":
            assert request.method == "POST"
            assert request.url.path == "/rest/v1/ghost_assignments"
            assert request.headers["prefer"] == "return=representation"
            fields = json.loads(request.content)
            assert set(fields) == {"execution_id", "employee_id"}
            row = {**fields, "owner_id": self.users[token]["id"]}
            self.claims.append(row)
            return httpx.Response(201, json=[row])
        if action == "logout":
            assert request.url.params["scope"] == "local"
            self.users.pop(token)
            return httpx.Response(204)
        assert action == "user"
        return httpx.Response(200, json=self.users[token])

    def login(self):
        session = auth.AuthSession()
        session.authenticate("user@example.org", "offline-test-password")
        assert session.verify()
        return session


def sign_in(app):
    app.text_input(key="auth_email").input("user@example.org")
    app.text_input(key="auth_password").input("offline-test-password")
    next(button for button in app.button if button.label == "Sign in").click().run()
    assert not app.exception
    return app
