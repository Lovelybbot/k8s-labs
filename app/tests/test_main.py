import asyncio
from unittest.mock import patch

import httpx
import pytest
from fastapi.testclient import TestClient
from prometheus_client import REGISTRY

from main import app

client = TestClient(app)


def test_health_returns_200():
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json() == {"status": "healthy"}


def test_metrics_endpoint_exposes_prometheus_format():
    # Сначала делаем запрос, чтобы счётчик точно увеличился
    client.get("/api/v1/data/1")

    response = client.get("/metrics")
    assert response.status_code == 200
    assert "http_requests_total" in response.text
    assert 'endpoint="/api/v1/data/{item_id}"' in response.text


def test_post_data_echoes_payload():
    payload = {"name": "test", "value": 42}
    response = client.post("/api/v1/data", json=payload)
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["received"] == payload
    assert 1 <= body["random_value"] <= 100


def test_get_item_by_id():
    response = client.get("/api/v1/data/7")
    assert response.status_code == 200
    assert response.json() == {"id": 7, "value": "item_7"}


def test_get_item_rejects_non_integer_id():
    response = client.get("/api/v1/data/abc")
    assert response.status_code == 422


def test_list_items_pagination():
    response = client.get("/api/v1/data", params={"limit": 5, "offset": 10})
    assert response.status_code == 200
    body = response.json()
    assert len(body["items"]) == 5
    assert body["items"][0]["id"] == 10
    assert body["limit"] == 5
    assert body["offset"] == 10


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 101}, {"offset": -1}])
def test_list_rejects_invalid_pagination(params):
    assert client.get("/api/v1/data", params=params).status_code == 422


def test_list_respects_total():
    assert len(client.get("/api/v1/data?offset=98&limit=10").json()["items"]) == 2
    assert client.get("/api/v1/data?offset=100").json()["items"] == []


def test_metrics_bound_cardinality_and_exclude_internal_requests():
    for path in ("/api/v1/data/123456", "/api/v1/data/987654", "/missing-a", "/missing-b"):
        client.get(path)
    client.get("/api/v1/health")
    client.get("/metrics")
    series = [sample for metric in REGISTRY.collect() for sample in metric.samples
              if sample.name == "http_requests_total"]
    endpoints = {sample.labels["endpoint"] for sample in series}
    assert "/api/v1/data/{item_id}" in endpoints
    assert "unmatched" in endpoints
    assert not endpoints.intersection({"/api/v1/health", "/metrics", "/missing-a", "/missing-b"})
    assert not any("123456" in endpoint or "987654" in endpoint for endpoint in endpoints)


def test_post_yields_while_processing():
    async def scenario():
        entered = asyncio.Event()
        release = asyncio.Event()

        async def processing_delay(_):
            entered.set()
            await release.wait()

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as api:
            with patch("main.asyncio.sleep", side_effect=processing_delay):
                post = asyncio.create_task(api.post("/api/v1/data", json={"test": 1}))
                try:
                    await asyncio.wait_for(entered.wait(), timeout=2)
                    response = await asyncio.wait_for(api.get("/api/v1/health"), timeout=2)
                    assert response.status_code == 200
                    assert not post.done()
                finally:
                    release.set()
                    await post

    asyncio.run(scenario())
