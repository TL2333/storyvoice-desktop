from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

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
    title="Novel Voice Studio API",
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
app.include_router(router)


@app.exception_handler(ProviderError)
async def provider_error(_: Request, exc: ProviderError) -> JSONResponse:
    status = 503 if exc.code in {"PROVIDER_UNAVAILABLE", "MODEL_INCOMPLETE"} else 422
    return JSONResponse(
        status_code=status,
        content={"detail": str(exc), "code": exc.code, "retryable": exc.retryable},
    )


@app.exception_handler(ValueError)
async def value_error(_: Request, exc: ValueError) -> JSONResponse:
    return JSONResponse(status_code=422, content={"detail": str(exc), "code": "VALIDATION_ERROR"})
