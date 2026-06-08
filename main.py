"""
InfluenceAI — FastAPI Backend Entry Point
Run: uvicorn main:app --reload --port 8000
Docs: http://localhost:8000/docs
"""
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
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

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)
settings = get_settings()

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

@app.get("/health")
def health():
    return {"status": "ok", "version": "1.0.0"}
