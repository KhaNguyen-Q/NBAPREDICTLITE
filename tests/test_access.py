"""Audit M1/M2: diagnostics are gated on the web profile, predict is rate-limited, docs can be hidden."""
from fastapi.testclient import TestClient

from api.services import access

DIAGNOSTIC_ROUTES = ["/features", "/monitoring", "/prediction-quality", "/pipeline-status", "/sample-features"]


def test_web_profile_hides_diagnostics_and_trims_health(api, monkeypatch):
    monkeypatch.setenv("SERVE_PROFILE", "web")
    monkeypatch.delenv("ADMIN_API_TOKEN", raising=False)
    with TestClient(api.app) as client:
        assert client.get("/health").json() == {"status": "ok"}
        for route in DIAGNOSTIC_ROUTES:
            assert client.get(route).status_code == 404, route
        assert "routes" not in client.get("/").json()


def test_admin_token_unlocks_diagnostics(api, monkeypatch):
    monkeypatch.setenv("SERVE_PROFILE", "web")
    monkeypatch.setenv("ADMIN_API_TOKEN", "s3cret")
    with TestClient(api.app) as client:
        assert client.get("/monitoring", headers={"X-Admin-Token": "wrong"}).status_code == 404
        ok = {"X-Admin-Token": "s3cret"}
        assert "default_team_model" in client.get("/health", headers=ok).json()
        for route in DIAGNOSTIC_ROUTES:
            assert client.get(route, headers=ok).status_code == 200, route


def test_sample_features_has_no_nan_500(api, monkeypatch):
    monkeypatch.setenv("SERVE_PROFILE", "full")
    monkeypatch.delenv("ADMIN_API_TOKEN", raising=False)
    with TestClient(api.app) as client:
        response = client.get("/sample-features")
    assert response.status_code == 200
    assert response.json()["sample"]["TEAM_ID"]


def test_predict_rate_limit(api, monkeypatch):
    monkeypatch.setattr(access, "PREDICT_LIMITER", access.SlidingWindowLimiter(2))
    body = {"home_team_id": 1, "away_team_id": 1}  # rejected fast with 400 after the limiter
    with TestClient(api.app) as client:
        codes = [client.post("/predict/team", json=body, headers={"cf-connecting-ip": "203.0.113.9"}).status_code for _ in range(3)]
        other = client.post("/predict/team", json=body, headers={"cf-connecting-ip": "203.0.113.10"}).status_code
    assert codes == [400, 400, 429]
    assert other == 400


def test_docs_flag(monkeypatch):
    from api.main import _api_docs_enabled

    monkeypatch.delenv("API_DOCS_ENABLED", raising=False)
    monkeypatch.setenv("SERVE_PROFILE", "web")
    assert _api_docs_enabled() is False
    monkeypatch.setenv("API_DOCS_ENABLED", "1")
    assert _api_docs_enabled() is True
    monkeypatch.delenv("API_DOCS_ENABLED")
    monkeypatch.setenv("SERVE_PROFILE", "full")
    assert _api_docs_enabled() is True
