from pydantic_settings import BaseSettings
from functools import lru_cache
from typing import Optional

class Settings(BaseSettings):
    # Database
    DATABASE_URL: str = "mysql+pymysql://aiinhome:Aiin%402026@72.61.226.68:3306/influenceai"

    # Security
    SECRET_KEY: str = "change-me-in-production"
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 1440

    # AI
    MISTRAL_API_KEY: Optional[str] = "IotlgX9OC7gWRj0WqHuT5xdhT1LNkNne"
    MISTRAL_MODEL: str = "mistral-large-latest"
    CHROMADB_PATH: str = "../chromadb_store"

    # Instagram / Meta
    INSTAGRAM_APP_ID: Optional[str] = None
    INSTAGRAM_APP_SECRET: Optional[str] = None
    FACEBOOK_APP_ID: Optional[str] = None
    FACEBOOK_APP_SECRET: Optional[str] = None
    META_REDIRECT_URI: str = "http://localhost:8000/auth/instagram/callback"

    # YouTube
    YOUTUBE_API_KEY: Optional[str] = None
    YOUTUBE_CLIENT_ID: Optional[str] = None
    YOUTUBE_CLIENT_SECRET: Optional[str] = None

    # SMTP
    SMTP_HOST: str = "smtp.gmail.com"
    SMTP_PORT: int = 587
    SMTP_USER: Optional[str] = None
    SMTP_PASS: Optional[str] = None
    SMTP_FROM_NAME: str = "InfluenceAI Platform"

    # App
    FRONTEND_URL: str = "http://localhost:5173"
    APP_ENV: str = "development"
    SQL_ECHO: bool = False

    class Config:
        env_file = ".env"
        extra = "ignore"

@lru_cache()
def get_settings():
    return Settings()
