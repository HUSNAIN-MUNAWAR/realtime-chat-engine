from fastapi import APIRouter, Depends, HTTPException, status
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from app.db.session import get_session
from app.realtime.manager import manager
from app.services.redis import get_redis

router = APIRouter()


async def _check_dependencies(session: AsyncSession, redis: Redis) -> bool:
    await session.execute(text("SELECT 1"))
    return bool(await redis.ping())


@router.get("/health")
async def health(
    session: AsyncSession = Depends(get_session), redis: Redis = Depends(get_redis)
):
    pong = await _check_dependencies(session, redis)
    return {
        "status": "ok",
        "database": "ok",
        "redis": "ok" if pong else "error",
        "active_connections": len(manager.connections),
    }


@router.get("/ready")
async def ready(
    session: AsyncSession = Depends(get_session), redis: Redis = Depends(get_redis)
):
    try:
        pong = await _check_dependencies(session, redis)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Dependencies unavailable",
        ) from exc
    if not pong:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Redis is unavailable",
        )
    return {"status": "ready", "database": "ok", "redis": "ok"}
