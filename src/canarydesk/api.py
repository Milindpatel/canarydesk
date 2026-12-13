"""HTTP API. Run with: uvicorn canarydesk.api:create_app --factory"""

from __future__ import annotations

import itertools
import math
import time
from importlib.resources import files

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, Field

from canarydesk import __version__
from canarydesk.bot import SupportBot
from canarydesk.config import Settings
from canarydesk.llm import GenerationError, Generator
from canarydesk.metrics import Metrics


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=1000)


class CitationOut(BaseModel):
    marker: int
    section_id: str
    title: str
    url: str


class AskResponse(BaseModel):
    answer: str
    handoff: bool
    handoff_reason: str
    citations: list[CitationOut]
    prompt_version: str
    model: str
    revision: str
    latency_ms: float


def _inject_fault(n: int, after: int, rate: float) -> bool:
    """True for exactly `rate` of the requests after the first `after` (deterministic)."""
    i = n - after
    return i > 0 and math.floor(i * rate) > math.floor((i - 1) * rate)


def create_app(settings: Settings | None = None, generator: Generator | None = None) -> FastAPI:
    settings = settings or Settings()
    bot = SupportBot.from_settings(settings, generator)
    metrics = Metrics()
    counter = itertools.count(1)
    app = FastAPI(title="canarydesk", version=__version__)
    identity = {
        "revision": settings.revision,
        "image": settings.image,
        "prompt_version": bot.prompt.version,
        "prompt_sha256": bot.prompt.short_hash,
        "provider": settings.provider,
        "model": bot.prompt.model if settings.provider == "claude" else "offline-extractive",
        "app_version": __version__,
    }

    @app.middleware("http")
    async def identify(request: Request, call_next):  # type: ignore[no-untyped-def]
        response = await call_next(request)
        response.headers["X-Canarydesk-Revision"] = settings.revision
        response.headers["X-Prompt-Version"] = bot.prompt.version
        return response

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz")
    def readyz() -> dict[str, object]:
        return {"status": "ready", "sections": len(bot.sections), **identity}

    @app.get("/version")
    def version() -> dict[str, str]:
        return identity

    @app.get("/metrics")
    def get_metrics() -> dict[str, object]:
        return {**identity, **metrics.snapshot()}

    @app.post("/v1/ask", response_model=AskResponse)
    def ask(body: AskRequest) -> AskResponse | JSONResponse:
        started = time.perf_counter()
        if settings.fault_rate and _inject_fault(
            next(counter), settings.fault_after, settings.fault_rate
        ):
            metrics.record(500, False, (time.perf_counter() - started) * 1000)
            return JSONResponse({"detail": "injected fault"}, status_code=500)
        try:
            answer = bot.answer(body.question)
        except GenerationError as e:
            metrics.record(503, True, (time.perf_counter() - started) * 1000)
            raise HTTPException(503, f"model unavailable: {e}") from e
        metrics.record(200, answer.handoff, answer.latency_ms)
        return AskResponse(
            answer=answer.text,
            handoff=answer.handoff,
            handoff_reason=answer.handoff_reason,
            citations=[CitationOut(**c.__dict__) for c in answer.citations],
            prompt_version=answer.prompt_version,
            model=answer.model,
            revision=settings.revision,
            latency_ms=answer.latency_ms,
        )

    @app.get("/", response_class=HTMLResponse)
    def index() -> str:
        return files("canarydesk").joinpath("static/index.html").read_text(encoding="utf-8")

    return app
