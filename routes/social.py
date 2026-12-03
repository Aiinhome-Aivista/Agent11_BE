# pyrefly: ignore [missing-import]
from fastapi import APIRouter, Depends, HTTPException, Body
from sqlalchemy.orm import Session
from pydantic import BaseModel
from typing import Optional
from datetime import datetime, timezone
import logging

from core.database import get_db
from core.security import get_current_user
from models.user import User, SocialAccount, SocialPlatform, InfluencerProfile
from agents.social_api import (
    parse_instagram_username, parse_youtube_channel, parse_facebook_page,
    get_youtube_stats, get_facebook_page_stats, get_instagram_stats_by_token,
    calculate_fraud_score,
)

router = APIRouter(prefix="/social", tags=["Social Media"])
logger = logging.getLogger(__name__)

class ConnectSocialRequest(BaseModel):
    platform: str            # instagram | youtube | facebook
    profile_url: str         # URL or handle pasted by influencer
    access_token: Optional[str] = None   # For IG/FB (from OAuth)
    platform_user_id: Optional[str] = None  # IG user_id from OAuth callback

@router.post("/connect")
async def connect_social_account(
    req: ConnectSocialRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Connect a social media account by URL.
    - YouTube: fetches public stats immediately using API key (no auth needed)
    - Instagram/Facebook: needs OAuth token (connect via /auth/instagram first)
    """
    platform = req.platform.lower()
    stats = None
    username = None
    platform_user_id = req.platform_user_id

    try:
        if platform == "youtube":
            stats = await get_youtube_stats(req.profile_url)
            username = stats.get("username")
            platform_user_id = stats.get("platform_user_id")

        elif platform == "instagram":
            if not req.access_token or not req.platform_user_id:
                raise HTTPException(
                    status_code=400,
                    detail="Instagram requires OAuth token. Please connect via /auth/instagram first."
                )
            stats = await get_instagram_stats_by_token(req.access_token, req.platform_user_id)
            username = stats.get("username")

        elif platform == "facebook":
            if not req.access_token:
                raise HTTPException(
                    status_code=400,
                    detail="Facebook requires a Page Access Token. Connect via /auth/instagram (Meta OAuth)."
                )
            page = parse_facebook_page(req.profile_url)
            if not page:
                raise HTTPException(status_code=400, detail="Invalid Facebook URL")
            stats = await get_facebook_page_stats(page, req.access_token)
            username = stats.get("username")
            platform_user_id = stats.get("platform_user_id")
        else:
            raise HTTPException(status_code=400, detail=f"Unsupported platform: {platform}")

    except HTTPException:
        raise
    except Exception as e:
        logger.error("Social API fetch failed (%s): %s", platform, e)
        raise HTTPException(status_code=502, detail=f"API fetch failed: {str(e)}")

    # Upsert social account record
    existing = db.query(SocialAccount).filter(
        SocialAccount.user_id == current_user.id,
        SocialAccount.platform == SocialPlatform(platform),
    ).first()

    if existing:
        acct = existing
    else:
        acct = SocialAccount(user_id=current_user.id, platform=SocialPlatform(platform))
        db.add(acct)

    acct.username = username
    acct.profile_url = req.profile_url
    acct.platform_user_id = platform_user_id
    acct.access_token = req.access_token
    acct.followers_count = stats.get("followers_count", 0)
    acct.following_count = stats.get("following_count", 0)
    acct.posts_count = stats.get("posts_count", 0)
    acct.avg_likes = stats.get("avg_likes", 0)
    acct.avg_comments = stats.get("avg_comments", 0)
    acct.avg_views = stats.get("avg_views", 0)
    acct.engagement_rate = stats.get("engagement_rate", 0)
    acct.subscribers_count = stats.get("subscribers_count", 0)
    acct.raw_api_data = stats.get("raw_api_data")
    acct.last_synced_at = datetime.now(timezone.utc)
    acct.is_verified = True

    # Update aggregated profile stats
    profile = db.query(InfluencerProfile).filter(InfluencerProfile.user_id == current_user.id).first()
    if profile:
        all_accounts = db.query(SocialAccount).filter(SocialAccount.user_id == current_user.id).all()
        total_followers = sum(a.followers_count for a in all_accounts)
        avg_engagement = sum(a.engagement_rate for a in all_accounts) / len(all_accounts) if all_accounts else 0
        profile.total_followers = total_followers
        profile.avg_engagement_rate = avg_engagement
        profile.fraud_score = calculate_fraud_score(stats)
        profile.last_stats_refresh = datetime.now(timezone.utc)

    db.commit()

    return {
        "message": f"{platform.title()} account connected successfully",
        "username": username,
        "stats": stats,
    }

@router.post("/refresh/{platform}")
async def refresh_social_stats(
    platform: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Re-fetch latest stats for a connected account."""
    acct = db.query(SocialAccount).filter(
        SocialAccount.user_id == current_user.id,
        SocialAccount.platform == SocialPlatform(platform),
    ).first()

    if not acct:
        raise HTTPException(status_code=404, detail="Account not connected")

    stats = None
    try:
        if platform == "youtube":
            stats = await get_youtube_stats(acct.profile_url)
        elif platform == "instagram":
            if acct.access_token and acct.platform_user_id:
                stats = await get_instagram_stats_by_token(acct.access_token, acct.platform_user_id)
        elif platform == "facebook":
            if acct.access_token and acct.platform_user_id:
                stats = await get_facebook_page_stats(acct.platform_user_id, acct.access_token)
    except Exception as e:
        logger.error("Social API refresh failed (%s): %s", platform, e)
        raise HTTPException(status_code=502, detail=f"Refresh failed: {str(e)}")

    if stats:
        acct.followers_count = stats.get("followers_count", acct.followers_count)
        acct.engagement_rate = stats.get("engagement_rate", acct.engagement_rate)
        acct.avg_likes = stats.get("avg_likes", acct.avg_likes)
        acct.avg_comments = stats.get("avg_comments", acct.avg_comments)
        acct.avg_views = stats.get("avg_views", acct.avg_views)
        acct.raw_api_data = stats.get("raw_api_data", acct.raw_api_data)
        acct.last_synced_at = datetime.now(timezone.utc)
        db.commit()

    return {"message": "Stats refreshed", "stats": stats}

@router.get("/me")
def my_social_accounts(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Get all connected social accounts for current user."""
    accounts = db.query(SocialAccount).filter(SocialAccount.user_id == current_user.id).all()
    return [
        {
            "id": a.id,
            "platform": a.platform,
            "username": a.username,
            "profile_url": a.profile_url,
            "followers_count": a.followers_count,
            "following_count": a.following_count,
            "posts_count": a.posts_count,
            "avg_likes": a.avg_likes,
            "avg_comments": a.avg_comments,
            "avg_views": a.avg_views,
            "engagement_rate": a.engagement_rate,
            "subscribers_count": a.subscribers_count,
            "last_synced_at": a.last_synced_at,
            "is_verified": a.is_verified,
        }
        for a in accounts
    ]
