import asyncio
from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import APIRouter, Depends, Response

from config.roles import MODELS
from config.settings import (
    API_PREFIX,
    APP_VERSION,
    GLOBAL_QUESTIONS_PER_DAY,
    GLOBAL_TOKENS_PER_DAY,
    MAX_CONCURRENT_RUNS,
    QUESTION_MAX_CHARS,
    RATE_PER_DAY,
    RATE_PER_MINUTE,
    VISION_FORMATS,
    VISION_LABEL,
    VISION_MAX_BYTES,
)
from crocol.app.api.deps import admit_other, container
from crocol.app.deps import AppContainer
from crocol.app.schemas import MetaResponse, ReadyResponse
from crocol.infrastructure.repository.spatials import SOURCE

router = APIRouter(prefix=API_PREFIX, tags=["health"])
State = Annotated[AppContainer, Depends(container)]
CHECK_TIMEOUT_S = 5.0


async def check_postgres(state: AppContainer) -> dict:

    if state.pool is None:
        return {"ok": False, "detail": "not configured"}
    async with state.pool.connection() as conn:
        await conn.execute("SELECT 1")
    return {"ok": True}


async def check_search_index(state: AppContainer) -> dict:

    if state.store is None:
        return {"ok": False, "detail": "not configured"}
    records = state.store.count()
    return {"ok": records > 0, "detail": f"{records} chunks"}


async def check_vision(state: AppContainer) -> dict:

    if state.vision is None:
        return {"ok": False, "detail": "not configured"}
    await asyncio.to_thread(getattr, state.vision, "session")
    return {"ok": True, "detail": VISION_LABEL}


async def probe(check: Callable[[AppContainer], Awaitable[dict]],
                state: AppContainer
                ) -> dict:

    try:
        return await asyncio.wait_for(check(state), CHECK_TIMEOUT_S)
    except Exception as exc:
        return {"ok": False, "detail": type(exc).__name__}


@router.get("/health")
async def health() -> dict:
    """Liveness: the process answers."""
    return {"status": "ok"}


@router.get("/ready", response_model=ReadyResponse,
            dependencies=[Depends(admit_other)])
async def ready(state: State, response: Response) -> dict:
    """Readiness of Postgres, the search index and the vision model (503 if not)."""
    checks = {
        "postgres": await probe(check_postgres, state),
        "search_index": await probe(check_search_index, state),
        "vision": await probe(check_vision, state),
    }
    is_ready = all(check["ok"] for check in checks.values())
    if not is_ready:
        response.status_code = 503
    return {"ready": is_ready, "checks": checks}


@router.get("/meta", response_model=MetaResponse,
            dependencies=[Depends(admit_other)])
async def meta(state: State) -> dict:
    """What the frontend shows: models, limits and today's usage."""
    return {
        "app": "Crocol",
        "version": APP_VERSION,
        "models": {**MODELS, "crack_segmentation": VISION_LABEL},
        "limits": {
            "questions_per_minute": RATE_PER_MINUTE,
            "questions_per_day_per_ip": RATE_PER_DAY,
            "questions_per_day": GLOBAL_QUESTIONS_PER_DAY,
            "tokens_per_day": GLOBAL_TOKENS_PER_DAY,
            "concurrent_runs": MAX_CONCURRENT_RUNS,
            "question_max_chars": QUESTION_MAX_CHARS,
            "image_max_bytes": VISION_MAX_BYTES,
            "image_formats": sorted(VISION_FORMATS),
        },
        "usage_today": state.spend.snapshot(),
        "citation_labels": {"spatial": SOURCE, "vision": VISION_LABEL},
    }
