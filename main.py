"""
InfluenceAI — FastAPI Backend Entry Point
Run: uvicorn main:app --reload --port 8000
Docs: http://localhost:8000/docs
"""
# pyrefly: ignore [missing-import]
from fastapi import FastAPI, Request
# pyrefly: ignore [missing-import]
from fastapi.middleware.cors import CORSMiddleware
# pyrefly: ignore [missing-import]
from fastapi.responses import JSONResponse
# pyrefly: ignore [missing-import]
from fastapi.staticfiles import StaticFiles
from contextlib import asynccontextmanager
import logging
import os

from core.config import get_settings
from core.database import Base, engine
from models.user import *  # noqa: import all models so Base knows them
from routes.auth import router as auth_router
from routes.social import router as social_router
from routes.influencers import router as influencers_router
from routes.main_routes import (
    campaigns_router, missions_router, agents_router,
    chat_router, kyc_router, payouts_router,
    rag_router, notifications_router,
)
from rag.chroma_store import seed_knowledge_base

settings = get_settings()


def configure_logging() -> None:
    """Show only essential app logs, requests, warnings, and errors in terminal."""
    logging.basicConfig(
        level=logging.WARNING,
        format="%(asctime)s | %(levelname)-7s | %(name)s: %(message)s",
        datefmt="%H:%M:%S",
        force=True,
    )

    # Keep application lifecycle/action logs at INFO
    for app_logger in ("main", "__main__", "core", "agents", "rag", "routes"):
        logging.getLogger(app_logger).setLevel(logging.INFO)

    # Suppress verbose INFO chatter from third-party libraries (warnings/errors still show)
    for noisy_logger in (
        "sqlalchemy.engine",
        "sqlalchemy.pool",
        "sqlalchemy.orm",
        "httpx",
        "httpcore",
        "chromadb",
        "onnxruntime",
        "huggingface_hub",
        "urllib3",
        "passlib",
        "watchfiles",
    ):
        logging.getLogger(noisy_logger).setLevel(logging.WARNING)

    # If SQL_ECHO is explicitly enabled for debugging, prevent duplicate output
    if settings.SQL_ECHO:
        sql_logger = logging.getLogger("sqlalchemy.engine.Engine")
        sql_logger.setLevel(logging.INFO)
        sql_logger.propagate = False


configure_logging()
logger = logging.getLogger(__name__)

@asynccontextmanager
async def lifespan(app: FastAPI):
    # ── Startup ──────────────────────────────────────────────────────────────
    logger.info("Creating MySQL tables…")
    Base.metadata.create_all(bind=engine)
    logger.info("MySQL tables ready.")
    
    logger.info("Seeding ChromaDB knowledge base…")
    seed_knowledge_base()
    logger.info("ChromaDB ready.")
    
    os.makedirs("uploads/kyc", exist_ok=True)
    
    yield
    
    # ── Shutdown ─────────────────────────────────────────────────────────────
    logger.info("Shutting down InfluenceAI backend.")

app = FastAPI(
    title="InfluenceAI — NBA Agent Platform",
    description="AI-powered influencer management: RAG chatbot, fraud detection, ROI prediction, real social API integration",
    version="1.0.0",
    lifespan=lifespan,
)

# ── CORS ─────────────────────────────────────────────────────────────────────
app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.FRONTEND_URL, "http://localhost:3000", "http://localhost:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class StripApiPrefixMiddleware:
    """Allow /api/* requests when a reverse proxy forwards without stripping /api."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") in ("http", "websocket"):
            path = scope.get("path", "")
            if path == "/api" or path.startswith("/api/"):
                updates = {"path": "/" if path == "/api" else path[4:]}
                raw_path = scope.get("raw_path")
                if isinstance(raw_path, (bytes, bytearray)):
                    if raw_path == b"/api":
                        updates["raw_path"] = b"/"
                    elif raw_path.startswith(b"/api/"):
                        updates["raw_path"] = raw_path[4:]
                scope = {**scope, **updates}
        await self.app(scope, receive, send)


# Registered after CORS so it executes first on incoming requests
app.add_middleware(StripApiPrefixMiddleware)

# ── Static uploads ────────────────────────────────────────────────────────────
os.makedirs("uploads", exist_ok=True)
app.mount("/uploads", StaticFiles(directory="uploads"), name="uploads")

# ── Routers ───────────────────────────────────────────────────────────────────
app.include_router(auth_router)
app.include_router(social_router)
app.include_router(influencers_router)
app.include_router(campaigns_router)
app.include_router(missions_router)
app.include_router(agents_router)
app.include_router(chat_router)
app.include_router(kyc_router)
app.include_router(payouts_router)
app.include_router(rag_router)
app.include_router(notifications_router)

@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    logger.exception("Unhandled error on %s %s", request.method, request.url.path)
    return JSONResponse(status_code=500, content={"detail": "Internal server error"})


@app.get("/health")
def health():
    return {"status": "ok", "version": "1.0.0"}
