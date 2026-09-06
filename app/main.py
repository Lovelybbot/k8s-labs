import asyncio
from contextlib import asynccontextmanager
import os

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from redis.asyncio import Redis
from redis.exceptions import RedisError
from prometheus_client import Counter, Histogram, generate_latest, CONTENT_TYPE_LATEST
from fastapi.responses import Response
import random
import time

from storage import RecordStore


@asynccontextmanager
async def lifespan(app):
    redis = Redis.from_url(
        os.getenv("REDIS_URL", "redis://localhost:6379/0"),
        decode_responses=True,
        socket_connect_timeout=2,
        socket_timeout=2,
        max_connections=20,
    )
    app.state.redis = redis
    app.state.records = RecordStore(redis)
    try:
        yield
    finally:
        await redis.aclose()


# Добавляем метаданные для Swagger
app = FastAPI(
    lifespan=lifespan,
    title="API приложения",
    description="Лабораторный стенд для изучения Kubernetes, мониторинга и API-интеграции",
    version="1.0.0",
    docs_url="/docs",           # Swagger UI
    redoc_url="/redoc",         # ReDoc
    openapi_url="/openapi.json" # OpenAPI схема
)

REQUESTS = Counter('http_requests_total', 'Total HTTP requests', ['method', 'endpoint'])
REQUEST_DURATION = Histogram('http_request_duration_seconds', 'Request duration', ['endpoint'])

@app.middleware("http")
async def metrics_middleware(request: Request, call_next):
    if request.url.path in {"/metrics", "/api/v1/health", "/api/v1/ready"}:
        return await call_next(request)
    start_time = time.perf_counter()
    try:
        return await call_next(request)
    finally:
        route = request.scope.get("route")
        endpoint = getattr(route, "path", "unmatched")
        method = request.method if request.method in {
            "GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS", "TRACE"
        } else "OTHER"
        REQUESTS.labels(method=method, endpoint=endpoint).inc()
        REQUEST_DURATION.labels(endpoint=endpoint).observe(time.perf_counter() - start_time)

@app.get("/metrics")
async def get_metrics():
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)

@app.get("/api/v1/health", tags=["Health"])
async def health():
    """
    Проверка здоровья сервиса
    
    Returns:
        dict: Статус сервиса
    """
    return {"status": "healthy"}


@app.exception_handler(RedisError)
async def redis_error_handler(request: Request, exc: RedisError):
    return JSONResponse(status_code=503, content={"detail": "Хранилище Redis недоступно"})


@app.get("/api/v1/ready", tags=["Health"])
async def ready(request: Request):
    await request.app.state.redis.ping()
    return {"status": "ready", "redis": "ok"}


@app.post("/api/v1/records", tags=["Records"], status_code=201)
async def create_record(data: dict, request: Request):
    """Сохранить JSON в Redis и вернуть ID записи."""
    return await request.app.state.records.create(data)


@app.get("/api/v1/records/{item_id}", tags=["Records"])
async def get_record(item_id: int, request: Request):
    record = await request.app.state.records.get(item_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Запись не найдена")
    return record


@app.get("/api/v1/records", tags=["Records"])
async def list_records(
    request: Request,
    limit: int = Query(default=10, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
):
    return await request.app.state.records.list(limit, offset)

@app.post("/api/v1/data", tags=["Data"])
async def post_data(data: dict):
    """
    Имитация обработки данных без сохранения записи
    
    Args:
        data (dict): Данные для записи
    
    Returns:
        dict: Результат операции с random_value
    """
    await asyncio.sleep(random.uniform(0.01, 0.1))
    return {
        "status": "ok",
        "received": data,
        "random_value": random.randint(1, 100),
        "timestamp": time.time()
    }

@app.get("/api/v1/data/{item_id}", tags=["Data"])
async def get_item(item_id: int):
    """
    Получение записи по ID
    
    Args:
        item_id (int): ID записи
    
    Returns:
        dict: Данные записи
    """
    return {"id": item_id, "value": f"item_{item_id}"}

@app.get("/api/v1/data", tags=["Data"])
async def get_all_items(
    limit: int = Query(default=10, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
):
    """
    Получение списка записей с пагинацией
    
    Args:
        limit (int): Количество записей
        offset (int): Смещение
    
    Returns:
        dict: Список записей и метаинформация
    """
    # Пример данных
    items = [{"id": i, "value": f"item_{i}"} for i in range(offset, min(offset + limit, 100))]
    return {
        "items": items,
        "total": 100,
        "limit": limit,
        "offset": offset
    }

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
