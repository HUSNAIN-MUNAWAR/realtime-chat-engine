import pytest
from fastapi import HTTPException

from app.api.routes.health import ready


class HealthySession:
    async def execute(self, _statement):
        return None


class HealthyRedis:
    async def ping(self):
        return True


class FailingSession:
    async def execute(self, _statement):
        raise RuntimeError("database unavailable")


@pytest.mark.asyncio
async def test_ready_checks_database_and_redis():
    assert await ready(HealthySession(), HealthyRedis()) == {
        "status": "ready",
        "database": "ok",
        "redis": "ok",
    }


@pytest.mark.asyncio
async def test_ready_returns_service_unavailable_when_dependency_fails():
    with pytest.raises(HTTPException) as exc_info:
        await ready(FailingSession(), HealthyRedis())

    assert exc_info.value.status_code == 503
