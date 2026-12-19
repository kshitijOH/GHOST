"""Offline OAuth integration with synthetic accounts, signed tokens and HTTP responses."""

import base64
import hashlib
import time
from datetime import timedelta
from types import SimpleNamespace
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import uuid4

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from google.auth import crypt, jwt

from ghost import config, google_views
from ghost.integrations import google_callback as callback, google_oauth as oauth
from ghost.integrations.google_actions import DRIVE_FILE, GMAIL_SEND, REDIRECT_URI
from tests.auth_support import OfflineAuth
from tests.test_app import configured_preview

CLIENT = "12345-test.apps.googleusercontent.com"
SECRET = "private-client-fixture"
TOKEN = "private-access-fixture"
CODE = "private-code-fixture"


@pytest.fixture(scope="module")
def keys():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    return crypt.RSASigner(key, key_id="test"), public.decode()


@pytest.fixture
def env(monkeypatch, tmp_path, keys):
    monkeypatch.setattr(config, "ENV_FILE", tmp_path / ".env")
    monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_ID", CLIENT)
    monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_SECRET", SECRET)
    monkeypatch.offline_auth = OfflineAuth(monkeypatch)
    auth = monkeypatch.offline_auth.login()
    session = oauth.GoogleSession(auth, auth.verify())
    state = SimpleNamespace(auth=auth, session=session, claims={}, grant={}, calls=[],
                            revoke=200, exchange=200, params={}, project=monkeypatch.offline_auth)
    # Exercise the route logic without binding a port in unit tests.
    monkeypatch.setattr(callback, "_Receiver", lambda *args: SimpleNamespace())
    monkeypatch.setattr(callback.Callback, "_listen", lambda self: None)

    def transport(request):
        state.calls.append(request.url.path)
        assert request.url.scheme == "https" and not request.url.query
        if request.url.path == "/revoke":
            assert parse_qs(request.content.decode()) == {"token": [TOKEN]}
            return httpx.Response(state.revoke, text=SECRET)
        if request.method == "GET":
            assert request.url.host == "www.googleapis.com"
            return httpx.Response(200, json={"test": keys[1]})
        form = parse_qs(request.content.decode())
        assert request.url.path == "/token" and form["client_secret"] == [SECRET]
        assert form["redirect_uri"] == [REDIRECT_URI] and form["code"] == [CODE]
        challenge = hashlib.sha256(form["code_verifier"][0].encode()).digest()
        assert base64.urlsafe_b64encode(challenge).decode().rstrip("=") == state.params["code_challenge"]
        now = int(time.time())
        claims = dict(iat=now, exp=now + 600, aud=CLIENT, iss="https://accounts.google.com",
                      sub="owner", email="a@example.org", email_verified=True,
                      nonce=state.params["nonce"]) | state.claims
        signed = jwt.encode(keys[0], claims).decode()
        return httpx.Response(state.exchange, json=dict(
            access_token=TOKEN, token_type="Bearer", expires_in=3600, id_token=signed,
            scope=state.params["scope"].replace("email", oauth._EMAIL_SCOPE),
        ) | state.grant)

    monkeypatch.setattr(oauth, "_http", lambda: httpx.Client(transport=httpx.MockTransport(transport)))
    yield state
    session.clear()


def launch(env, scope=DRIVE_FILE):
    session = env.session
    session.begin(scope)
    flow = session._flow
    path = urlsplit(session.launch_url).path
    status, location, cookie = flow.route(path, "")
    assert status == 303 and flow.route(path, "")[0] == 400
    assert urlsplit(location).netloc == "accounts.google.com"
    env.params = {k: v[0] for k, v in parse_qs(urlsplit(location).query).items()}
    assert env.params["code_challenge_method"] == "S256"
    assert env.params["access_type"] == "online" and env.params["redirect_uri"] == REDIRECT_URI
    assert SECRET not in location and flow.verifier not in location
    return flow, f"ghost_google_callback={cookie}"


def reply(env, scope=DRIVE_FILE):
    flow, cookie = launch(env, scope)
    path = "/oauth2/callback?" + urlencode({"state": env.params["state"], "code": CODE})
    assert flow.route(path, cookie) == (303, "/oauth2/done", "")
    assert flow.route(path, cookie)[0] == 400
    env.session.finish()
    env.session.finish()


def test_incremental_consent_and_revoke(env, caplog):
    reply(env)
    first = env.session.connection
    assert first.capabilities == {DRIVE_FILE} and env.calls.count("/token") == 1
    reply(env, GMAIL_SEND)
    account = env.session.connection
    assert account.capabilities == {DRIVE_FILE, GMAIL_SEND}
    env.session.disconnect(account.connection_id)
    env.session.disconnect(first.connection_id, confirmed=True)
    assert env.session.connection == account
    env.session.disconnect(account.connection_id, confirmed=True)
    env.session.disconnect(account.connection_id, confirmed=True)
    assert env.calls.count("/revoke") == 1 and not env.session.connection
    assert not env.session._token
    for private in (TOKEN, CODE, SECRET):
        assert private not in caplog.text + repr(env.session) + repr(config.load_settings())


def test_state_cookie_replay_denial_and_cancel(env):
    flow, cookie = launch(env)
    path = f"/oauth2/callback?state={env.params['state']}"
    for invalid in ("/other?code=x", path + "&code=x&code=y", path + "&code=x&error=y",
                    path + "&state=x&code=x", path + "&iss=other&code=x",
                    "/oauth2/callback?state=wrong&code=x"):
        assert flow.route(invalid, cookie)[0] == 400
    assert flow.route(path + "&code=x", "")[0] == 400
    env.session.finish()
    assert "Waiting" in env.session.notice
    assert flow.route(path + "&error=access_denied", cookie)[0] == 303
    env.session.finish()
    assert not env.session.connection and not env.calls
    flow, cookie = launch(env)
    env.session.cancel()
    assert flow.route(path + "&code=x", cookie)[0] == 400


@pytest.mark.parametrize("changes", [
    {"iss": "https://wrong.example"}, {"aud": "wrong"}, {"azp": "wrong"},
    {"exp": 1}, {"nonce": "wrong"}, {"email_verified": False},
    {"sub": ""}, {"at_hash": "wrong"},
])
def test_identity_rejection(env, changes):
    env.claims.update(changes)
    reply(env)
    assert env.session.connection is None and not env.session._token
    assert env.session.notice == oauth._FAILED


@pytest.mark.parametrize("grant", [
    {"id_token": "invalid"}, {"expires_in": 0}, {"token_type": "Basic"},
    {"access_token": ""}, {"scope": "openid email"},
    {"scope": f"openid email {DRIVE_FILE} {GMAIL_SEND}"},
])
def test_invalid_grants(env, grant):
    env.grant.update(grant)
    reply(env)
    assert not env.session.connection and env.calls.count("/token") == 1


def test_lost_identity_during_exchange(env, monkeypatch):
    exchange = oauth._exchange

    def logout(*args):
        result = exchange(*args)
        env.auth.invalidate()
        return result

    monkeypatch.setattr(oauth, "_exchange", logout)
    reply(env)
    assert env.session.connection is None and env.session._token is None


def test_expired_and_cross_session_flows(env, monkeypatch):
    flow, cookie = launch(env)
    other = env.project.login()
    foreign = oauth.GoogleSession(other, env.auth.verify())
    foreign.begin(DRIVE_FILE)
    assert not foreign.launch_url and not foreign.connection
    monkeypatch.setattr(callback, "monotonic", lambda: flow._deadline + 1)
    assert flow.route(f"/oauth2/callback?state={env.params['state']}&code=x", cookie)[0] == 400
    env.session.finish()
    assert not env.session.launch_url and not env.calls


def test_changed_google_account_and_expiry(env, monkeypatch):
    reply(env)
    account = env.session.connection
    env.claims["sub"] = "other"
    reply(env, GMAIL_SEND)
    assert env.session.connection == account and account.capabilities == {DRIVE_FILE}
    monkeypatch.setattr(oauth, "utc_now", lambda: account.expires_at + timedelta(seconds=1))
    assert env.session.connection is None and env.session._token is None
    assert "expired" in env.session.notice


def test_revoke_failure_clears_local_session(env):
    reply(env)
    env.revoke = 503
    env.session.disconnect(env.session.connection.connection_id, confirmed=True)
    assert not env.session.connection and not env.session._token
    assert "unconfirmed" in env.session.notice and SECRET not in env.session.notice


def test_token_failure_does_not_retry(env):
    env.exchange = 503
    reply(env)
    assert not env.session.connection and env.calls == ["/token"]
    assert TOKEN not in env.session.notice


def test_settings_and_busy_port(env, monkeypatch):
    assert oauth.configured()
    monkeypatch.setattr(callback, "_Receiver", busy_port)
    env.session.begin(GMAIL_SEND)
    assert not env.session.launch_url and "port unavailable" in env.session.notice
    monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_ID", "invalid")
    assert not oauth.configured()
    env.session.begin(GMAIL_SEND)
    assert not env.session.launch_url and SECRET not in env.session.notice


def busy_port(*args):
    raise OSError("private failure")


def test_dashboard_connection_and_logout(env, monkeypatch, tmp_path):
    monkeypatch.setattr(google_views, "_local_dashboard", lambda: True)
    app, gemini, tavily = configured_preview(monkeypatch, tmp_path)
    session = app.session_state["ghost_session"].google
    env.session = session
    app.button(key="google_sheets").click().run()
    flow, cookie = launch(env)
    assert flow.route(f"/oauth2/callback?state={env.params['state']}&code={CODE}", cookie)[0] == 303
    app.button(key="google_finish").click().run()
    assert not app.exception and session.connection.capabilities == {DRIVE_FILE}
    key = session.connection.connection_id
    app.run()
    assert app.button(key=f"disconnect_{key}").disabled
    assert env.calls.count("/token") == 1 and TOKEN not in str(app.text)
    app.button(key="logout").click().run()
    assert not app.exception and not session._token and not session.connection
    gemini.assert_not_called()
    tavily.assert_not_called()


def test_dashboard_revocation_bound_to_explicit_confirmation(env, monkeypatch, tmp_path):
    monkeypatch.setattr(google_views, "_local_dashboard", lambda: True)
    app, gemini, tavily = configured_preview(monkeypatch, tmp_path)
    env.session = app.session_state["ghost_session"].google
    reply(env)
    key = env.session.connection.connection_id
    app.run()
    app.checkbox(key=f"revoke_{key}").check().run()
    assert not app.exception and env.calls.count("/revoke") == 0
    app.button(key=f"disconnect_{key}").click().run()
    assert not app.exception and not env.session.connection
    app.run()
    assert env.calls.count("/revoke") == 1
    gemini.assert_not_called()
    tavily.assert_not_called()


def test_invalid_signature_rejected(env, keys, monkeypatch):
    encode = jwt.encode

    def tamper(*args, **kwargs):
        body, signature = encode(*args, **kwargs).rsplit(b".", 1)
        return body + b"." + (b"B" if signature[:1] == b"A" else b"A") + signature[1:]

    monkeypatch.setattr(jwt, "encode", tamper)
    reply(env)
    assert not env.session.connection and not env.session._token
    assert env.session.notice == oauth._FAILED
