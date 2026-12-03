# pyrefly: ignore [missing-import]
from fastapi import APIRouter, Depends, HTTPException, Query
# pyrefly: ignore [missing-import]
from sqlalchemy.orm import Session, joinedload
from typing import Optional, List
from core.database import get_db
from core.security import get_current_user, require_admin
from models.user import User, InfluencerProfile, SocialAccount

router = APIRouter(prefix="/influencers", tags=["Influencers"])

@router.get("")
def list_influencers(
    niche: Optional[str] = None,
    min_followers: Optional[int] = None,
    min_engagement: Optional[float] = None,
    kyc_status: Optional[str] = None,
    skip: int = Query(0, ge=0),
    limit: int = Query(50, le=200),
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    query = (
        db.query(User, InfluencerProfile)
        .join(InfluencerProfile, User.id == InfluencerProfile.user_id)
        .filter(User.role == "influencer", User.is_active == True)
    )
    if niche:
        # Accept either the legacy `niche` column or any entry of the new
        # JSON `niches` list. We use a JSON containment check on MySQL.
        # pyrefly: ignore [missing-import]
        from sqlalchemy import or_
        try:
            query = query.filter(
                or_(
                    InfluencerProfile.niche.ilike(f"%{niche}%"),
                    InfluencerProfile.niches.like(f'%"{niche.lower()}"%'),
                )
            )
        except Exception:
            query = query.filter(InfluencerProfile.niche.ilike(f"%{niche}%"))
    if min_followers:
        query = query.filter(InfluencerProfile.total_followers >= min_followers)
    if min_engagement:
        query = query.filter(InfluencerProfile.avg_engagement_rate >= min_engagement)
    if kyc_status:
        query = query.filter(InfluencerProfile.kyc_status == kyc_status)

    total = query.count()
    rows = query.offset(skip).limit(limit).all()

    user_ids = [user.id for user, _ in rows]
    socials_by_user: dict[int, list[SocialAccount]] = {}
    if user_ids:
        for social in (
            db.query(SocialAccount)
            .filter(SocialAccount.user_id.in_(user_ids))
            .all()
        ):
            socials_by_user.setdefault(social.user_id, []).append(social)

    needs_commit = False
    result = []
    for user, profile in rows:
        socials = socials_by_user.get(user.id, [])

        # Dynamically calculate if profile still has 0
        total_followers = profile.total_followers or 0
        avg_engagement = profile.avg_engagement_rate or 0.0

        if total_followers == 0 and socials:
            calculated_followers = sum(s.followers_count or 0 for s in socials)
            if calculated_followers > 0:
                total_followers = calculated_followers
                profile.total_followers = calculated_followers
                needs_commit = True

        if avg_engagement == 0 and socials:
            rates = [s.engagement_rate for s in socials if s.engagement_rate is not None]
            calculated_engagement = sum(rates) / len(rates) if rates else 0.0
            if calculated_engagement > 0:
                avg_engagement = calculated_engagement
                profile.avg_engagement_rate = calculated_engagement
                needs_commit = True

        result.append({
            "id": user.id,
            "full_name": user.full_name,
            "email": user.email,
            "niche": profile.niche,
            # New list of niches; falls back to wrapping the legacy single
            # value so clients always get an array to render.
            "niches": profile.niches if profile.niches else (
                [profile.niche] if profile.niche else []
            ),
            "total_followers": total_followers,
            "avg_engagement_rate": avg_engagement,
            "fraud_score": profile.fraud_score,
            "kyc_status": profile.kyc_status,
            "city": profile.city,
            "social_platforms": [
                {
                    "platform": s.platform,
                    "username": s.username,
                    "followers": s.followers_count,
                    "engagement": s.engagement_rate,
                    "profile_url": s.profile_url,
                }
                for s in socials
            ],
        })

    if needs_commit:
        db.commit()

    return {"total": total, "influencers": result}

@router.get("/{influencer_id}")
def get_influencer(
    influencer_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if current_user.role != "admin" and current_user.id != influencer_id:
        raise HTTPException(status_code=403, detail="Access denied")

    user = db.query(User).filter(User.id == influencer_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="Influencer not found")

    profile = db.query(InfluencerProfile).filter(InfluencerProfile.user_id == user.id).first()
    socials = db.query(SocialAccount).filter(SocialAccount.user_id == user.id).all()
    total_followers = profile.total_followers if profile else 0
    avg_engagement = profile.avg_engagement_rate if profile else 0
    
    if total_followers == 0 and socials:
        total_followers = sum(s.followers_count or 0 for s in socials)
        
    if avg_engagement == 0 and socials:
        rates = [s.engagement_rate for s in socials if s.engagement_rate is not None]
        avg_engagement = sum(rates) / len(rates) if rates else 0.0

    return {
        "id": user.id,
        "full_name": user.full_name,
        "email": user.email,
        "profile": {
            "niche": profile.niche if profile else None,
            "niches": (profile.niches if (profile and profile.niches) else
                       ([profile.niche] if (profile and profile.niche) else [])),
            "bio": profile.bio if profile else None,
            "city": profile.city if profile else None,
            "total_followers": total_followers,
            "avg_engagement_rate": avg_engagement,
            "fraud_score": profile.fraud_score if profile else 0,
            "kyc_status": profile.kyc_status if profile else "not_submitted",
            "roi_score": profile.roi_score if profile else 0,
        },
        "social_accounts": [
            {
                "platform": s.platform,
                "username": s.username,
                "profile_url": s.profile_url,
                "followers_count": s.followers_count,
                "following_count": s.following_count,
                "posts_count": s.posts_count,
                "avg_likes": s.avg_likes,
                "avg_comments": s.avg_comments,
                "avg_views": s.avg_views,
                "engagement_rate": s.engagement_rate,
                "subscribers_count": s.subscribers_count,
                "last_synced_at": s.last_synced_at,
            }
            for s in socials
        ],
    }

@router.patch("/{influencer_id}/profile")
def update_profile(
    influencer_id: int,
    niche: Optional[str] = None,
    bio: Optional[str] = None,
    city: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if current_user.id != influencer_id and current_user.role != "admin":
        raise HTTPException(status_code=403, detail="Access denied")
    profile = db.query(InfluencerProfile).filter(InfluencerProfile.user_id == influencer_id).first()
    if not profile:
        raise HTTPException(status_code=404, detail="Profile not found")
    if niche: profile.niche = niche
    if bio: profile.bio = bio
    if city: profile.city = city
    db.commit()
    return {"message": "Profile updated"}