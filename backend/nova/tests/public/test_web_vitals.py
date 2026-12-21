"""Contract tests for the browser web-vitals beacon."""

from __future__ import annotations


async def test_web_vital_beacon_returns_204(client):
    response = await client.post(
        "/api/vitals",
        json={"name": "LCP", "value": 1234.5, "rating": "good"},
    )
    assert response.status_code == 204, response.text
    assert response.content == b""


async def test_web_vital_rejects_negative_and_unknown_metrics(client):
    negative = await client.post("/api/vitals", json={"name": "CLS", "value": -0.1, "rating": "good"})
    assert negative.status_code == 422

    unknown = await client.post("/api/vitals", json={"name": "FID", "value": 1, "rating": "good"})
    assert unknown.status_code == 422


async def test_web_vital_metric_appears_in_scrape(client, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "metrics_token", "vitals-secret")
    await client.post(
        "/api/vitals",
        json={"name": "INP", "value": 180, "rating": "good", "route": "post"},
    )
    response = await client.get("/metrics", headers={"Authorization": "Bearer vitals-secret"})
    assert response.status_code == 200
    assert "xblog_web_vital_inp_milliseconds_count" in response.text
    assert 'route="post"' in response.text


async def test_app_rejects_oversized_request_body(client):
    """FastAPI's app-level cap protects direct backend exposure too."""
    response = await client.post(
        "/api/vitals",
        content=b"x" * (6 * 1024 * 1024 + 1),
        headers={"content-type": "application/json"},
    )
    assert response.status_code == 413


async def test_web_vital_rejects_an_unbounded_route(client):
    response = await client.post(
        "/api/vitals",
        json={"name": "LCP", "value": 1200, "rating": "good", "route": "/posts/secret"},
    )
    assert response.status_code == 422
