from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.middleware.base import RequestResponseEndpoint
from starlette.responses import Response

from backend.api.routes import router
from backend.config import get_settings
from backend.providers.base import ProviderError
from backend.utils.logging import configure_logging
from backend.workers.persistent import PersistentJobWorker


settings = get_settings()
worker = PersistentJobWorker()


@asynccontextmanager
async def lifespan(_: FastAPI):
    configure_logging(settings.workspace_root)
    worker.start()
    yield
    worker.stop()


app = FastAPI(
    title="StoryVoice Desktop Local API",
    version="0.1.0",
    description="Local API for authorized EPUB narration workflows.",
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def reject_non_loopback_clients(
    request: Request, call_next: RequestResponseEndpoint
) -> Response:
    """Keep the API local even if someone bypasses the supported sidecar launcher."""

    if request.client is None or request.client.host != "127.0.0.1":
        return JSONResponse(
            status_code=403,
            content={"detail": "StoryVoice Desktop API only accepts 127.0.0.1 clients"},
        )
    return await call_next(request)


app.include_router(router)


@app.exception_handler(ProviderError)
async def provider_error(_: Request, exc: ProviderError) -> JSONResponse:
    unavailable = {
        "PROVIDER_UNAVAILABLE",
        "SOURCE_MISSING",
        "MODEL_MISSING",
        "MODEL_INCOMPLETE",
        "DEPENDENCY_MISSING",
        "CUDA_UNAVAILABLE",
        "INFERENCE_FAILED",
    }
    status = 503 if exc.code in unavailable else 422
    return JSONResponse(
        status_code=status,
        content={
            "detail": str(exc),
            "code": exc.code,
            "subtype": exc.subtype,
            "retryable": exc.retryable,
        },
    )


@app.exception_handler(ValueError)
async def value_error(_: Request, exc: ValueError) -> JSONResponse:
    return JSONResponse(status_code=422, content={"detail": str(exc), "code": "VALIDATION_ERROR"})
