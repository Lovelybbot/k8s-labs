"""Общий для реплик журнал записей в Redis; ID — позиция в append-only списке."""

import json

from redis.asyncio import Redis


class RecordStore:
    def __init__(self, redis: Redis):
        self.redis = redis
        self.key = "myapp:records:v1"

    async def create(self, data: dict) -> dict:
        # Один RPUSH атомарно добавляет запись и выдаёт уникальный ID между репликами.
        item_id = await self.redis.rpush(self.key, json.dumps(data, ensure_ascii=False))
        return {"id": item_id, "data": data}

    async def get(self, item_id: int) -> dict | None:
        if item_id < 1:
            return None
        payload = await self.redis.lindex(self.key, item_id - 1)
        return None if payload is None else {"id": item_id, "data": json.loads(payload)}

    async def list(self, limit: int, offset: int) -> dict:
        # Счётчик и страница относятся к одному снимку при конкурентной записи.
        async with self.redis.pipeline(transaction=True) as pipe:
            pipe.llen(self.key)
            pipe.lrange(self.key, offset, offset + limit - 1)
            total, payloads = await pipe.execute()
        return {
            "items": [{"id": offset + index + 1, "data": json.loads(payload)}
                      for index, payload in enumerate(payloads)],
            "total": total,
            "limit": limit,
            "offset": offset,
        }
