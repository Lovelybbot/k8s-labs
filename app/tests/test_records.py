import asyncio
import os
from unittest.mock import AsyncMock, patch

import fakeredis.aioredis
import pytest
from fastapi.testclient import TestClient
from redis.asyncio import Redis
from redis.exceptions import ConnectionError

from main import app
from storage import RecordStore


@pytest.fixture
def records_client():
    backend = fakeredis.aioredis.FakeRedis(decode_responses=True)
    with patch("main.Redis.from_url", return_value=backend), TestClient(app) as client:
        yield client


def test_create_read_and_list(records_client):
    payload = {"message": "Привет", "nested": {"value": 42}}
    response = records_client.post("/api/v1/records", json=payload)
    assert response.status_code == 201
    assert response.json() == {"id": 1, "data": payload}
    assert records_client.get("/api/v1/records/1").json() == response.json()
    assert records_client.get("/api/v1/records").json() == {
        "items": [response.json()], "total": 1, "limit": 10, "offset": 0,
    }


def test_pagination_and_missing_records(records_client):
    for index in range(5):
        records_client.post("/api/v1/records", json={"index": index})
    body = records_client.get("/api/v1/records?offset=3&limit=10").json()
    assert body["total"] == 5
    assert [item["id"] for item in body["items"]] == [4, 5]
    assert records_client.get("/api/v1/records?offset=5").json()["items"] == []
    for item_id in (0, -1, 6):
        assert records_client.get(f"/api/v1/records/{item_id}").status_code == 404
    assert records_client.get("/api/v1/records?limit=101").status_code == 422
    assert records_client.get("/api/v1/records?offset=-1").status_code == 422


def test_redis_failure_does_not_fail_liveness(records_client):
    assert records_client.get("/api/v1/ready").status_code == 200
    with patch.object(app.state.redis, "ping", new=AsyncMock(side_effect=ConnectionError("offline"))):
        assert records_client.get("/api/v1/ready").status_code == 503
        assert records_client.get("/api/v1/health").status_code == 200
    with patch.object(app.state.redis, "rpush", new=AsyncMock(side_effect=ConnectionError("offline"))):
        response = records_client.post("/api/v1/records", json={})
        assert response.status_code == 503
        assert "offline" not in response.text


def test_two_app_replicas_share_records_and_unique_ids():
    async def scenario():
        server = fakeredis.FakeServer()
        first = fakeredis.aioredis.FakeRedis(server=server, decode_responses=True)
        second = fakeredis.aioredis.FakeRedis(server=server, decode_responses=True)
        stores = [RecordStore(first), RecordStore(second)]
        try:
            records = await asyncio.gather(*[
                stores[index % 2].create({"index": index}) for index in range(30)
            ])
            assert sorted(record["id"] for record in records) == list(range(1, 31))
            for record in records:
                assert await stores[1].get(record["id"]) == record
        finally:
            await first.aclose()
            await second.aclose()
    asyncio.run(scenario())


@pytest.mark.skipif(not os.getenv("TEST_REDIS_URL"), reason="TEST_REDIS_URL не задан")
def test_real_redis_survives_client_reconnection():
    """CI запускает настоящий Redis; локально достаточно fakeredis."""
    async def scenario():
        import uuid
        key = f"myapp:test:{uuid.uuid4().hex}"
        first = Redis.from_url(os.environ["TEST_REDIS_URL"], decode_responses=True)
        second = Redis.from_url(os.environ["TEST_REDIS_URL"], decode_responses=True)
        store = RecordStore(first)
        store.key = key
        try:
            saved = await store.create({"source": "redis integration test"})
            await first.aclose()
            reconnected = RecordStore(second)
            reconnected.key = key
            assert await reconnected.get(saved["id"]) == saved
            assert (await reconnected.list(10, 0))["total"] == 1
        finally:
            await first.aclose()
            await second.delete(key)
            await second.aclose()
    asyncio.run(scenario())
