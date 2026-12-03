# pyrefly: ignore [missing-import]
from fastapi import APIRouter, Depends, HTTPException, status
# pyrefly: ignore [missing-import]
from fastapi.security import OAuth2PasswordRequestForm
# pyrefly: ignore [missing-import]
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session
from pydantic import BaseModel, EmailStr
from typing import Optional, List
from datetime import datetime
import logging

from core.database import get_db
from core.security import hash_password, verify_password, create_access_token, get_current_user
from core.config import get_settings
from core.encryption import generate_salt
from models.user import User, UserRole, InfluencerProfile
from agents.social_api import exchange_instagram_code, get_instagram_oauth_url

router = APIRouter(prefix="/auth", tags=["Auth"])
settings = get_settings()
logger = logging.getLogger(__name__)

class RegisterRequest(BaseModel):
    email: EmailStr
    password: str
    full_name: str
    role: str = "influencer"
    # `niches` is the new multi-select field. `niche` is kept so older
    # clients posting a single string still work.
    niches: Optional[List[str]] = None
    niche: Optional[str] = None

class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user_id: int
    full_name: str
    role: str
    email: str

@router.post("/register", response_model=TokenResponse, status_code=201)
def register(req: RegisterRequest, db: Session = Depends(get_db)):
    if db.query(User).filter(User.email == req.email).first():
        raise HTTPException(status_code=400, detail="Email already registered")
    
    user = User(
        email=req.email,
        hashed_password=hash_password(req.password),
        full_name=req.full_name,
        role=UserRole(req.role),
        # Generate a per-user salt up front so any future KYC encryption uses
        # a stable salt without needing a later mutation step.
        kyc_encryption_salt=generate_salt(),
    )
    db.add(user)
    db.flush()
    
    if req.role == "influencer":
        # Normalize incoming niches: accept either a list (`niches`) or a
        # single string (`niche`). Store the list in `niches` and keep the
        # first entry in `niche` for backward compatibility with legacy code
        # paths that still read the single-value column.
        niches_list: List[str] = []
        if req.niches:
            niches_list = [n.strip().lower() for n in req.niches if n and n.strip()]
        elif req.niche:
            niches_list = [req.niche.strip().lower()]
        first_niche = niches_list[0] if niches_list else None

        profile = InfluencerProfile(
            user_id=user.id,
            niche=first_niche,
            niches=niches_list or None,
        )
        db.add(profile)
    
    db.commit()
    db.refresh(user)
    
    token = create_access_token({"sub": str(user.id), "role": user.role})
    return TokenResponse(
        access_token=token,
        user_id=user.id,
        full_name=user.full_name,
        role=user.role,
        email=user.email,
    )

@router.post("/login", response_model=TokenResponse)
def login(form: OAuth2PasswordRequestForm = Depends(), db: Session = Depends(get_db)):
    user = db.query(User).filter(User.email == form.username).first()
    if not user or not verify_password(form.password, user.hashed_password):
        raise HTTPException(status_code=401, detail="Invalid email or password")
    if not user.is_active:
        raise HTTPException(status_code=403, detail="Account is disabled")
    
    token = create_access_token({"sub": str(user.id), "role": user.role})
    return TokenResponse(
        access_token=token,
        user_id=user.id,
        full_name=user.full_name,
        role=user.role,
        email=user.email,
    )

@router.get("/me")
def me(current_user: User = Depends(get_current_user)):
    return {
        "id": current_user.id,
        "email": current_user.email,
        "full_name": current_user.full_name,
        "role": current_user.role,
        "profile_pic": current_user.profile_pic,
        "created_at": current_user.created_at,
    }

@router.get("/instagram")
async def instagram_oauth_start():
    """Redirect user to Meta OAuth for Instagram login."""
    if not settings.INSTAGRAM_APP_ID:
        raise HTTPException(status_code=503, detail="Instagram OAuth not configured. Set INSTAGRAM_APP_ID in .env")
    url = await get_instagram_oauth_url()
    return RedirectResponse(url=url)

@router.get("/instagram/callback")
async def instagram_oauth_callback(
    code: Optional[str] = None,
    error: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Handle Instagram OAuth callback — exchange code for tokens."""
    if error:
        raise HTTPException(status_code=400, detail=f"OAuth error: {error}")
    if not code:
        raise HTTPException(status_code=400, detail="No code in callback")
    
    try:
        result = await exchange_instagram_code(code)
        return {
            "message": "Instagram connected successfully",
            "instagram_accounts": result["instagram_accounts"],
            "expires_in_seconds": result.get("expires_in"),
        }
    except Exception as e:
        logger.error("Instagram OAuth exchange failed: %s", e)
        raise HTTPException(status_code=400, detail=f"OAuth exchange failed: {str(e)}")
