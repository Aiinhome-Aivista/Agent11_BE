"""Combined routes for campaigns, missions, agents, chat, KYC, payouts."""
# pyrefly: ignore [missing-import]
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Body, Form
# pyrefly: ignore [missing-import]
from sqlalchemy.orm import Session
from pydantic import BaseModel
from typing import Optional, List
from datetime import datetime, timezone
import os, uuid, aiofiles, logging
from agents.ai_agents import run_fraud_analysis, predict_roi, rag_chat, score_influencer_for_campaign, score_kyc_document, generate_post_insights, score_document_relevance

from core.database import get_db
from core.security import get_current_user, require_admin, verify_password
from core.encryption import generate_salt, encrypt_bytes, decrypt_file_to_bytes
from core.email import email_kyc_approved, email_kyc_rejected, email_payout_processed, email_new_mission, email_fraud_alert, email_kyc_submitted_admin
from core.config import get_settings
# from models.user import (
#     User, Campaign, CampaignStatus, Mission, MissionAssignment, MissionStatus,
#     KYCDocument, KYCStatus, Payout, PayoutStatus, ChatHistory,
#     RAGDocument, InfluencerProfile, Notification, SocialPlatform, Brand,
#     SocialAccount,
# )
from models.user import (
    User, Campaign, CampaignStatus, Mission, MissionAssignment, MissionStatus,
    KYCDocument, KYCStatus, Payout, PayoutStatus, ChatHistory,
    RAGDocument, InfluencerProfile, Notification, SocialPlatform, Brand,
    SocialAccount,
)
from rag.chroma_store import upsert_document, query_knowledge, get_collection_stats, delete_document, list_documents

from agents.social_api import calculate_fraud_score

settings = get_settings()
logger = logging.getLogger(__name__)

# ═══ CAMPAIGNS ═══════════════════════════════════════════════════════════════

campaigns_router = APIRouter(prefix="/campaigns", tags=["Campaigns"])

class CampaignCreate(BaseModel):
    name: str
    description: Optional[str] = None
    niche_target: Optional[str] = None
    budget: float = 0
    target_platforms: Optional[List[str]] = None
    min_followers: int = 10000
    min_engagement: float = 2.0
    hashtags: Optional[List[str]] = None
    deliverables: Optional[str] = None

@campaigns_router.get("")
def list_campaigns(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    q = db.query(Campaign)
    if current_user.role != "admin":
        q = q.filter(Campaign.status == CampaignStatus.active)
    return [
        {
            "id": c.id, "name": c.name, "description": c.description,
            "niche_target": c.niche_target, "budget": c.budget,
            "status": c.status, "start_date": c.start_date, "end_date": c.end_date,
            "target_platforms": c.target_platforms, "hashtags": c.hashtags,
            "deliverables": c.deliverables, "predicted_roi": c.predicted_roi,
            "total_reach": c.total_reach,
        }
        for c in q.all()
    ]

@campaigns_router.post("", status_code=201)
def create_campaign(req: CampaignCreate, db: Session = Depends(get_db), _: User = Depends(require_admin)):
    camp = Campaign(**req.dict(), created_by=_.id)
    db.add(camp); db.commit(); db.refresh(camp)
    return {"id": camp.id, "name": camp.name, "status": camp.status}

@campaigns_router.patch("/{campaign_id}/status")
def update_campaign_status(campaign_id: int, status: str, db: Session = Depends(get_db), _: User = Depends(require_admin)):
    c = db.query(Campaign).filter(Campaign.id == campaign_id).first()
    if not c: raise HTTPException(404, "Campaign not found")
    c.status = CampaignStatus(status); db.commit()
    return {"message": f"Campaign set to {status}"}

# ═══ MISSIONS ════════════════════════════════════════════════════════════════

missions_router = APIRouter(prefix="/missions", tags=["Missions"])

class MissionCreate(BaseModel):
    campaign_id: int
    title: str
    description: Optional[str] = None
    content_type: Optional[str] = None
    # Legacy single-platform; preserved so old clients still work.
    platform: Optional[str] = None
    # New: list of platforms a mission targets, plus a territory string
    # (e.g. "India", "Mumbai", "South Asia") admins fill on the form.
    platforms: Optional[List[str]] = None
    territory: Optional[str] = None
    reward_amount: float = 0
    deadline: Optional[datetime] = None
    requirements: Optional[dict] = None

class AssignMission(BaseModel):
    influencer_id: int

class SubmitMission(BaseModel):
    # Single-URL submission for missions with one platform (backward compat).
    submission_url: Optional[str] = None
    # New: { "instagram": "...", "youtube": "..." } for multi-platform missions.
    submission_urls: Optional[dict] = None
    notes: Optional[str] = None

@missions_router.get("")
def list_missions(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    if current_user.role == "admin":
        missions = db.query(Mission).all()
    else:
        missions = (
            db.query(Mission)
            .join(MissionAssignment, Mission.id == MissionAssignment.mission_id)
            .filter(MissionAssignment.influencer_id == current_user.id)
            .all()
        )
    result = []
    for m in missions:
        assignment = None
        if current_user.role == "influencer":
            assignment = db.query(MissionAssignment).filter(
                MissionAssignment.mission_id == m.id,
                MissionAssignment.influencer_id == current_user.id,
            ).first()
        result.append({
            "id": m.id, "title": m.title, "description": m.description,
            "content_type": m.content_type, "platform": m.platform,
            # Always expose a `platforms` list — fall back to wrapping the
            # single legacy `platform` value so the UI can render uniformly.
            "platforms": m.platforms if m.platforms else (
                [m.platform.value if hasattr(m.platform, "value") else m.platform]
                if m.platform else []
            ),
            "territory": m.territory,
            "reward_amount": m.reward_amount, "deadline": m.deadline,
            "campaign_id": m.campaign_id, "requirements": m.requirements,
            "assignment_status": assignment.status if assignment else None,
            "submission_url": assignment.submission_url if assignment else None,
            "submission_urls": (assignment.submission_urls if assignment else None),
        })
    return result

@missions_router.get("/assignments")
def list_all_assignments(db: Session = Depends(get_db), _: User = Depends(require_admin)):
    assignments = db.query(MissionAssignment, Mission, User)\
        .join(Mission, MissionAssignment.mission_id == Mission.id)\
        .join(User, MissionAssignment.influencer_id == User.id)\
        .all()
    return [
        {
            "assignment_id": a.id,
            "mission_id": a.mission_id,
            "influencer_id": a.influencer_id,
            "mission_title": m.title,
            "influencer_name": u.full_name,
            "status": a.status,
            "submission_url": a.submission_url,
            "submission_urls": a.submission_urls,
            "submitted_at": a.submitted_at,
            "reward_amount": m.reward_amount,
            # Expose mission-level platform info so the admin review UI can
            # render one row per platform and run analytics per URL.
            "platform": m.platform.value if hasattr(m.platform, "value") and m.platform else m.platform,
            "platforms": m.platforms if m.platforms else (
                [m.platform.value if hasattr(m.platform, "value") else m.platform]
                if m.platform else []
            ),
            "territory": m.territory,
        }
        for a, m, u in assignments
    ]

@missions_router.post("", status_code=201)
def create_mission(req: MissionCreate, db: Session = Depends(get_db), _: User = Depends(require_admin)):
    # Build the row from the request, but coerce the platform fields so both
    # legacy single-platform clients and new multi-platform clients work:
    #   - If `platforms` (list) is supplied, store it and set the legacy
    #     `platform` Enum column to the first entry (for back-compat queries).
    #   - If only `platform` (single str) is supplied, mirror it into the
    #     `platforms` list of length 1.
    data = req.dict()
    platforms_list = data.pop("platforms", None)
    single_platform = data.pop("platform", None)

    cleaned_platforms: List[str] = []
    if platforms_list:
        cleaned_platforms = [p.strip().lower() for p in platforms_list if p and p.strip()]
    elif single_platform:
        cleaned_platforms = [single_platform.strip().lower()]

    legacy_platform_value = cleaned_platforms[0] if cleaned_platforms else None

    m = Mission(
        **data,
        platform=(SocialPlatform(legacy_platform_value)
                  if legacy_platform_value in {p.value for p in SocialPlatform}
                  else None),
        platforms=cleaned_platforms or None,
    )
    db.add(m)
    
    # Auto-activate the campaign if it is in draft mode
    campaign = db.query(Campaign).filter(Campaign.id == req.campaign_id).first()
    if campaign and campaign.status == CampaignStatus.draft:
        campaign.status = CampaignStatus.active
        
    db.commit()
    db.refresh(m)
    return {"id": m.id, "title": m.title}

@missions_router.post("/{mission_id}/assign")
def assign_mission(mission_id: int, body: AssignMission, db: Session = Depends(get_db), _: User = Depends(require_admin)):
    mission = db.query(Mission).filter(Mission.id == mission_id).first()
    if not mission: raise HTTPException(404, "Mission not found")
    influencer = db.query(User).filter(User.id == body.influencer_id).first()
    if not influencer: raise HTTPException(404, "Influencer not found")
    
    existing = db.query(MissionAssignment).filter(
        MissionAssignment.mission_id == mission_id,
        MissionAssignment.influencer_id == body.influencer_id,
    ).first()
    if existing: raise HTTPException(400, "Already assigned")
    
    a = MissionAssignment(mission_id=mission_id, influencer_id=body.influencer_id)
    db.add(a)
    
    notif = Notification(
        user_id=body.influencer_id,
        title="New Mission Assigned",
        message=f"You've been assigned: {mission.title} — Reward: ₹{mission.reward_amount:,.0f}",
        type="mission",
    )
    db.add(notif)
    db.commit()
    
    email_new_mission(
        influencer.email, influencer.full_name,
        mission.title, mission.reward_amount,
        str(mission.deadline.date()) if mission.deadline else "TBD",
    )
    return {"message": "Mission assigned and email sent"}

@missions_router.delete("/{mission_id}/assign/{influencer_id}")
def unassign_mission(mission_id: int, influencer_id: int, db: Session = Depends(get_db), _: User = Depends(require_admin)):
    assignment = db.query(MissionAssignment).filter(
        MissionAssignment.mission_id == mission_id,
        MissionAssignment.influencer_id == influencer_id
    ).first()
    if not assignment:
        raise HTTPException(404, "Assignment not found")
    
    db.delete(assignment)
    db.commit()
    return {"message": "Mission unassigned"}

@missions_router.post("/{mission_id}/submit")
def submit_mission(
    mission_id: int,
    body: SubmitMission,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    a = db.query(MissionAssignment).filter(
        MissionAssignment.mission_id == mission_id,
        MissionAssignment.influencer_id == current_user.id,
    ).first()
    if not a: raise HTTPException(404, "Assignment not found")

    # Reject empty submissions: at least one URL must arrive in either
    # `submission_url` or the `submission_urls` dict.
    if not body.submission_url and not body.submission_urls:
        raise HTTPException(400, "Provide submission_url or submission_urls")

    a.status = MissionStatus.submitted

    # Persist whichever shape was sent. If the influencer posted to multiple
    # platforms, store the dict and additionally pick a primary URL (first
    # non-empty value) into the legacy `submission_url` column so older
    # screens that only read that field still light up.
    if body.submission_urls:
        # Filter out empties so the JSON only has real entries.
        clean = {
            (k.lower() if isinstance(k, str) else k): v.strip()
            for k, v in body.submission_urls.items()
            if v and str(v).strip()
        }
        a.submission_urls = clean or None
        a.submission_url = next(iter(clean.values()), None) if clean else body.submission_url
    else:
        a.submission_url = body.submission_url
        a.submission_urls = None

    a.submission_notes = body.notes
    a.submitted_at = datetime.now(timezone.utc)
    db.commit()
    return {"message": "Mission submitted for review"}

@missions_router.post("/{assignment_id}/approve")
def approve_mission(assignment_id: int, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    a = db.query(MissionAssignment).filter(MissionAssignment.id == assignment_id).first()
    if not a: raise HTTPException(404, "Not found")
    a.status = MissionStatus.approved
    a.approved_by = admin.id
    a.approved_at = datetime.now(timezone.utc)
    
    mission = db.query(Mission).filter(Mission.id == a.mission_id).first()
    payout = Payout(
        influencer_id=a.influencer_id,
        mission_assignment_id=a.id,
        amount=mission.reward_amount if mission else 0,
    )
    db.add(payout)
    db.commit()
    return {"message": "Approved and payout queued"}

@missions_router.get("/{assignment_id}/insights")
async def get_mission_insights(
    assignment_id: int,
    platform: Optional[str] = None,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    """Get post performance insights for a mission assignment.

    If the assignment has per-platform submission URLs, an optional
    `platform` query param selects which one to analyse (e.g. "instagram").
    When omitted, the legacy single submission URL is used.
    """
    assignment = db.query(MissionAssignment).filter(MissionAssignment.id == assignment_id).first()
    if not assignment:
        raise HTTPException(404, "Assignment not found")

    mission = db.query(Mission).filter(Mission.id == assignment.mission_id).first()
    influencer = db.query(User).filter(User.id == assignment.influencer_id).first()

    # Resolve the URL to analyse: prefer the explicit platform pick, fall
    # back to the legacy single submission_url.
    submission_url = ""
    if platform and assignment.submission_urls:
        submission_url = assignment.submission_urls.get(platform.lower(), "") or ""
    if not submission_url:
        submission_url = assignment.submission_url or ""

    mission_title = mission.title if mission else "Unknown Mission"
    influencer_name = influencer.full_name if influencer else "Unknown"

    insights = await generate_post_insights(
        submission_url=submission_url,
        mission_title=mission_title,
        influencer_name=influencer_name,
    )

    return {
        "assignment_id": assignment_id,
        "mission_id": assignment.mission_id,
        "influencer_id": assignment.influencer_id,
        "mission_title": mission_title,
        "influencer_name": influencer_name,
        "submission_url": submission_url,
        "platform": platform,
        **insights,
    }

# ═══ AGENTS ══════════════════════════════════════════════════════════════════

agents_router = APIRouter(prefix="/agents", tags=["AI Agents"])

@agents_router.get("/recommend/{campaign_id}")
async def recommend_influencers(
    campaign_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    campaign = db.query(Campaign).filter(Campaign.id == campaign_id).first()
    if not campaign: raise HTTPException(404, "Campaign not found")
    
    profiles = (
        db.query(User, InfluencerProfile)
        .join(InfluencerProfile, User.id == InfluencerProfile.user_id)
        .filter(User.role == "influencer", User.is_active == True)
        .all()
    )
    
    scored = []
    for user, profile in profiles:
        result = score_influencer_for_campaign(
            {
                "total_followers": profile.total_followers,
                "avg_engagement_rate": profile.avg_engagement_rate,
                "niche": profile.niche or "",
                "fraud_score": profile.fraud_score,
                "kyc_status": profile.kyc_status.value if profile.kyc_status else "not_submitted",
            },
            {
                "niche_target": campaign.niche_target or "",
                "min_followers": campaign.min_followers,
                "min_engagement": campaign.min_engagement,
            },
        )
        if result["eligible"]:
            scored.append({
                "influencer_id": user.id,
                "name": user.full_name,
                "score": result["score"],
                "reasons": result["reasons"],
                "followers": profile.total_followers,
                "engagement": profile.avg_engagement_rate,
                "niche": profile.niche,
            })
    
    scored.sort(key=lambda x: x["score"], reverse=True)
    return {"campaign_id": campaign_id, "recommendations": scored[:20]}

@agents_router.get("/fraud/{influencer_id}")
async def fraud_check(
    influencer_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    user = db.query(User).filter(User.id == influencer_id).first()
    if not user: raise HTTPException(404, "Influencer not found")
    profile = db.query(InfluencerProfile).filter(InfluencerProfile.user_id == influencer_id).first()
    if not profile: raise HTTPException(404, "Profile not found")

    social_accounts = db.query(SocialAccount).filter(SocialAccount.user_id == influencer_id).all()

    total_posts = sum(s.posts_count or 0 for s in social_accounts)
    total_following = sum(s.following_count or 0 for s in social_accounts)
    total_followers = profile.total_followers or sum(s.followers_count or 0 for s in social_accounts)

    # Calculate engagement from raw stats if stored value is 0
    avg_engagement = profile.avg_engagement_rate or 0
    if avg_engagement == 0 and social_accounts:
        stored_eng = [s.engagement_rate for s in social_accounts if s.engagement_rate and s.engagement_rate > 0]
        if stored_eng:
            avg_engagement = sum(stored_eng) / len(stored_eng)
        else:
            # Calculate from avg_likes + avg_comments vs followers
            total_likes = sum(s.avg_likes or 0 for s in social_accounts)
            total_comments = sum(s.avg_comments or 0 for s in social_accounts)
            total_acc_followers = sum(s.followers_count or 0 for s in social_accounts)
            if total_acc_followers > 0:
                avg_engagement = ((total_likes + total_comments) / total_acc_followers) * 100

    # Pass like/comment totals for bot-pattern detection (already calculated above for engagement fallback)
    fraud_avg_likes = sum(s.avg_likes or 0 for s in social_accounts)
    fraud_avg_comments = sum(s.avg_comments or 0 for s in social_accounts)

    result = await run_fraud_analysis({
        "total_followers": total_followers,
        "avg_engagement_rate": avg_engagement,
        "following_count": total_following,
        "posts_count": total_posts,
        "avg_likes": fraud_avg_likes,
        "avg_comments": fraud_avg_comments,
        "platform": "multi-platform",
    })

    profile.fraud_score = result["fraud_score"]
    db.commit()

    if result["fraud_score"] > 60:
        email_fraud_alert(settings.SMTP_USER or "admin@example.com", user.full_name, result["fraud_score"])

    return result



@agents_router.get("/roi")
def roi_predict(
    campaign_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    campaign = db.query(Campaign).filter(Campaign.id == campaign_id).first()
    if not campaign: raise HTTPException(404, "Campaign not found")

    # Primary: get influencers already assigned to this campaign's missions
    assignments = (
        db.query(MissionAssignment, InfluencerProfile)
        .join(InfluencerProfile, MissionAssignment.influencer_id == InfluencerProfile.user_id)
        .join(Mission, MissionAssignment.mission_id == Mission.id)
        .filter(Mission.campaign_id == campaign_id)
        .all()
    )

    influencer_list = [
        {"total_followers": p.total_followers, "avg_engagement_rate": p.avg_engagement_rate}
        for _, p in assignments
    ]

    # Fallback: if no assignments yet, use eligible influencers (KYC approved, low fraud, meets mins)
    eligible_profiles = []
    if not influencer_list:
        eligible_profiles = (
            db.query(InfluencerProfile)
            .filter(
                InfluencerProfile.kyc_status == KYCStatus.approved,
                InfluencerProfile.total_followers >= campaign.min_followers,
                InfluencerProfile.avg_engagement_rate >= campaign.min_engagement,
                InfluencerProfile.fraud_score <= 50,
            )
            .limit(20)
            .all()
        )
        influencer_list = [
            {"total_followers": p.total_followers, "avg_engagement_rate": p.avg_engagement_rate}
            for p in eligible_profiles
        ]

    # Last resort: if still empty, use reasonable defaults based on campaign params
    if not influencer_list:
        influencer_list = [
            {
                "total_followers": campaign.min_followers,
                "avg_engagement_rate": campaign.min_engagement,
            }
        ]

    result = predict_roi(
        budget=campaign.budget,
        influencers=influencer_list,
        campaign_niche=campaign.niche_target or "lifestyle",
    )
    result["influencers_used"] = len(influencer_list)
    result["data_source"] = (
        "assigned" if assignments
        else "eligible_pool" if eligible_profiles
        else "estimate"
    )

    campaign.predicted_roi = result["predicted_roi"]
    db.commit()

    return result

# ═══ CHAT (RAG) ══════════════════════════════════════════════════════════════

chat_router = APIRouter(prefix="/chat", tags=["AI Chat"])

class ChatRequest(BaseModel):
    message: str
    session_id: Optional[str] = None
    conversation_history: Optional[List[dict]] = None

@chat_router.post("")
async def chat(
    req: ChatRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    profile = db.query(InfluencerProfile).filter(InfluencerProfile.user_id == current_user.id).first()
    
    user_context = {
        "name": current_user.full_name,
        "niche": profile.niche if profile else "not specified",
        "followers": profile.total_followers if profile else 0,
        "active_campaigns": "fetched from DB",
    }
    
    result = await rag_chat(
        user_message=req.message,
        user_context=user_context,
        conversation_history=req.conversation_history or [],
    )
    
    history = ChatHistory(
        user_id=current_user.id,
        session_id=req.session_id or str(uuid.uuid4()),
        user_message=req.message,
        ai_response=result["response"],
        sources_used=result["sources"],
    )
    db.add(history); db.commit()
    
    return result

@chat_router.get("/history")
def chat_history(
    limit: int = 20,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    rows = (
        db.query(ChatHistory)
        .filter(ChatHistory.user_id == current_user.id)
        .order_by(ChatHistory.created_at.desc())
        .limit(limit)
        .all()
    )
    return [
        {"user": r.user_message, "ai": r.ai_response, "sources": r.sources_used, "at": r.created_at}
        for r in rows
    ]

# ═══ KYC ═════════════════════════════════════════════════════════════════════

kyc_router = APIRouter(prefix="/kyc", tags=["KYC"])
UPLOAD_DIR = "uploads/kyc"
os.makedirs(UPLOAD_DIR, exist_ok=True)


@kyc_router.post("/upload")
async def upload_kyc(
    doc_type: str,
    file: UploadFile = File(...),
    password: str = Form(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Upload a KYC document.

    The influencer must re-enter their account password. Two reasons:
      1. We use that password (plus a per-user salt) to derive an encryption
         key and store the file as ciphertext at rest (PAN/Aadhaar/bank
         details never live on disk in plaintext).
      2. It double-confirms the action, since KYC submission has downstream
         compliance impact.
    """
    if file.content_type not in ["application/pdf", "image/jpeg", "image/png"]:
        raise HTTPException(400, "Only PDF, JPG, PNG allowed")
    if file.size and file.size > 5 * 1024 * 1024:
        raise HTTPException(400, "File too large (max 5MB)")

    # Verify the supplied password against the bcrypt hash on the user.
    if not verify_password(password, current_user.hashed_password):
        raise HTTPException(401, "Incorrect password")

    # Ensure the user has an encryption salt. Users registered before this
    # feature shipped will not, so lazily generate one and persist it.
    if not current_user.kyc_encryption_salt:
        current_user.kyc_encryption_salt = generate_salt()
        db.flush()

    # Read the upload into memory, encrypt it, and write only ciphertext to
    # disk. The `.enc` suffix is a signal to the view endpoint that this
    # file needs decryption.
    plaintext = await file.read()
    try:
        ciphertext = encrypt_bytes(plaintext, password, current_user.kyc_encryption_salt)
    except Exception as e:
        logger.exception("KYC encryption failed for user_id=%s", current_user.id)
        raise HTTPException(500, f"Encryption failed: {e}")

    original_ext = os.path.splitext(file.filename or "")[1] or ".bin"
    filename = f"{current_user.id}_{doc_type}_{uuid.uuid4().hex[:8]}{original_ext}.enc"
    filepath = os.path.join(UPLOAD_DIR, filename)

    async with aiofiles.open(filepath, "wb") as f:
        await f.write(ciphertext)

    # If the same doc_type was previously rejected, clear that record so the
    # influencer's re-upload becomes the live, pending document. (We still
    # keep the history by leaving the row intact and just marking status.)
    existing = (
        db.query(KYCDocument)
        .filter(
            KYCDocument.user_id == current_user.id,
            KYCDocument.doc_type == doc_type,
            KYCDocument.status == KYCStatus.rejected,
        )
        .order_by(KYCDocument.uploaded_at.desc())
        .first()
    )

    doc = KYCDocument(
        user_id=current_user.id,
        doc_type=doc_type,
        file_path=filepath,
        # safe_score/safe_score_reason intentionally left null — the LLM
        # scoring is no longer used; admins review documents manually.
    )
    db.add(doc)

    # Update profile KYC status to pending
    profile = db.query(InfluencerProfile).filter(InfluencerProfile.user_id == current_user.id).first()
    if profile:
        profile.kyc_status = KYCStatus.pending

    db.commit()

    # Notify admin about new KYC submission
    admin_email = settings.SMTP_USER or "admin@example.com"
    try:
        email_kyc_submitted_admin(
            admin_email,
            current_user.full_name,
            current_user.email,
            doc_type,
        )
    except Exception:
        pass  # email failures shouldn't block the upload

    return {
        "message": "Document uploaded for review",
        "doc_type": doc_type,
        "was_resubmission": existing is not None,
    }


@kyc_router.get("")
def list_kyc(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Influencer-facing list of their own KYC docs.

    Now includes rejection_reason and rejected_at so the influencer can see
    *why* a document was rejected and *when*, then re-upload.
    """
    docs = (
        db.query(KYCDocument)
        .filter(KYCDocument.user_id == current_user.id)
        .order_by(KYCDocument.uploaded_at.desc())
        .all()
    )
    # Collapse to the most recent doc per doc_type so the UI shows the
    # current state (e.g. the new pending upload supersedes the old rejected
    # one). Older rows are still available via the admin endpoint.
    by_type: dict = {}
    for d in docs:
        if d.doc_type not in by_type:
            by_type[d.doc_type] = d
    return [
        {
            "id": d.id,
            "doc_type": d.doc_type,
            "status": d.status,
            "uploaded_at": d.uploaded_at,
            "rejection_reason": d.rejection_reason,
            "rejected_at": d.rejected_at,
        }
        for d in by_type.values()
    ]


@kyc_router.get("/admin/stats")
def kyc_stats(
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    # pyrefly: ignore [missing-import]
    from sqlalchemy import func

    total = db.query(func.count(KYCDocument.id)).scalar()
    approved = db.query(func.count(KYCDocument.id)).filter(KYCDocument.status == KYCStatus.approved).scalar()
    rejected = db.query(func.count(KYCDocument.id)).filter(KYCDocument.status == KYCStatus.rejected).scalar()
    pending = db.query(func.count(KYCDocument.id)).filter(KYCDocument.status == KYCStatus.pending).scalar()

    return {
        "total": total,
        "approved": approved,
        "rejected": rejected,
        "pending": pending,
    }


@kyc_router.get("/admin/all")
def list_all_kyc(
    status: Optional[str] = None,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    """Admin: list all KYC documents across all users with user info.

    Note: `file_path` points at the ciphertext on disk. Admins cannot view
    the file via a static URL — they must call `POST /kyc/{doc_id}/view`
    with the influencer's password.
    """
    query = db.query(KYCDocument, User).join(User, KYCDocument.user_id == User.id)
    if status:
        query = query.filter(KYCDocument.status == KYCStatus(status))
    rows = query.order_by(KYCDocument.uploaded_at.desc()).all()
    return [
        {
            "id": d.id,
            "doc_type": d.doc_type,
            "status": d.status,
            "rejection_reason": d.rejection_reason,
            "uploaded_at": d.uploaded_at,
            "verified_at": d.verified_at,
            "rejected_at": d.rejected_at,
            "user_id": u.id,
            "user_name": u.full_name,
            "user_email": u.email,
            # `file_path` and safe_score deliberately not returned — admins
            # must use the password-gated view endpoint to see the document.
        }
        for d, u in rows
    ]


class KYCViewRequest(BaseModel):
    password: str


@kyc_router.post("/{doc_id}/view")
def view_kyc_document(
    doc_id: int,
    body: KYCViewRequest,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    """Admin: fetch a decrypted KYC document for review.

    Requires the influencer's account password. The password is verified
    against the bcrypt hash on the user record; if it matches, we re-derive
    the encryption key and stream the decrypted bytes back as base64 so the
    React side can render PDFs or images inline without separate plumbing.
    """
    doc = db.query(KYCDocument).filter(KYCDocument.id == doc_id).first()
    if not doc:
        raise HTTPException(404, "Document not found")

    owner = db.query(User).filter(User.id == doc.user_id).first()
    if not owner:
        raise HTTPException(404, "Document owner not found")

    if not verify_password(body.password, owner.hashed_password):
        raise HTTPException(400, "Incorrect password — cannot decrypt document")

    if not os.path.exists(doc.file_path):
        raise HTTPException(404, "Stored file is missing")

    # Files uploaded with the new flow carry a `.enc` suffix and need to be
    # decrypted with the owner's password + per-user salt. Anything else is
    # treated as a legacy plaintext upload and served as-is — still
    # password-gated to keep the access control consistent.
    is_encrypted = doc.file_path.endswith(".enc")
    try:
        if is_encrypted:
            if not owner.kyc_encryption_salt:
                logger.error("Missing KYC encryption salt for user_id=%s", owner.id)
                raise HTTPException(500, "Missing encryption salt for this user")
            plaintext = decrypt_file_to_bytes(
                doc.file_path, body.password, owner.kyc_encryption_salt
            )
        else:
            with open(doc.file_path, "rb") as f:
                plaintext = f.read()
    except ValueError:
        # Wrong password manifests as a Fernet InvalidToken inside the
        # encryption helper. The password we already verified is the
        # *current* one; if it can't decrypt the file, the user changed
        # their password between upload and now — surface that clearly.
        raise HTTPException(
            409,
            "Could not decrypt: the influencer's password appears to have changed "
            "since this document was uploaded. They will need to re-upload it.",
        )
    except Exception as e:
        logger.exception("KYC decryption failed for doc_id=%s", doc_id)
        raise HTTPException(500, f"Decryption failed: {e}")

    # Figure out a MIME type from the *original* extension. The stored
    # filename looks like  "12_pan_abcd1234.pdf.enc"  → the second-to-last
    # part is the real extension.
    base_no_enc = doc.file_path[:-4] if is_encrypted else doc.file_path
    ext = os.path.splitext(base_no_enc)[1].lower()
    mime = {
        ".pdf": "application/pdf",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
    }.get(ext, "application/octet-stream")

    import base64 as _b64
    return {
        "doc_id": doc.id,
        "doc_type": doc.doc_type,
        "user_name": owner.full_name,
        "user_email": owner.email,
        "mime_type": mime,
        "filename": os.path.basename(base_no_enc),
        "size_bytes": len(plaintext),
        "content_base64": _b64.b64encode(plaintext).decode("ascii"),
    }


@kyc_router.post("/{doc_id}/approve")
def approve_kyc(doc_id: int, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    doc = db.query(KYCDocument).filter(KYCDocument.id == doc_id).first()
    if not doc: raise HTTPException(404, "Not found")
    doc.status = KYCStatus.approved
    doc.verified_by = admin.id
    doc.verified_at = datetime.now(timezone.utc)
    # Clear any stale rejection metadata if this doc was previously rejected
    # and the same row is being re-approved.
    doc.rejection_reason = None
    doc.rejected_at = None
    
    # Check if all docs are approved
    all_docs = db.query(KYCDocument).filter(KYCDocument.user_id == doc.user_id).all()
    required = {"aadhaar", "pan", "bank_statement"}
    approved_types = {d.doc_type for d in all_docs if d.status == KYCStatus.approved}
    
    profile = db.query(InfluencerProfile).filter(InfluencerProfile.user_id == doc.user_id).first()
    if profile and required.issubset(approved_types):
        profile.kyc_status = KYCStatus.approved
    
    user = db.query(User).filter(User.id == doc.user_id).first()
    db.commit()
    
    if user:
        try:
            email_kyc_approved(user.email, user.full_name)
        except Exception:
            pass
    
    return {"message": "KYC document approved"}

@kyc_router.post("/{doc_id}/reject")
def reject_kyc(doc_id: int, reason: str = Body(..., embed=True), db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    doc = db.query(KYCDocument).filter(KYCDocument.id == doc_id).first()
    if not doc: raise HTTPException(404, "Not found")
    doc.status = KYCStatus.rejected
    doc.rejection_reason = reason
    # Record the rejection timestamp so the influencer sees *when* it was
    # rejected, alongside the reason.
    doc.rejected_at = datetime.now(timezone.utc)
    
    profile = db.query(InfluencerProfile).filter(InfluencerProfile.user_id == doc.user_id).first()
    if profile:
        profile.kyc_status = KYCStatus.rejected
    
    user = db.query(User).filter(User.id == doc.user_id).first()
    db.commit()
    
    if user:
        try:
            email_kyc_rejected(user.email, user.full_name, reason)
        except Exception:
            pass
    
    return {"message": "KYC document rejected"}

# ═══ PAYOUTS ════════════════════════════════════════════════════════════════

payouts_router = APIRouter(prefix="/payouts", tags=["Payouts"])

@payouts_router.get("")
def list_payouts(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    if current_user.role == "admin":
        payouts = db.query(Payout).all()
    else:
        payouts = db.query(Payout).filter(Payout.influencer_id == current_user.id).all()
    return [
        {
            "id": p.id, "amount": p.amount, "status": p.status,
            "payment_method": p.payment_method, "transaction_id": p.transaction_id,
            "processed_at": p.processed_at, "created_at": p.created_at,
        }
        for p in payouts
    ]

@payouts_router.post("/{payout_id}/process")
def process_payout(payout_id: int, transaction_id: Optional[str] = None, db: Session = Depends(get_db), _: User = Depends(require_admin)):
    payout = db.query(Payout).filter(Payout.id == payout_id).first()
    if not payout: raise HTTPException(404, "Payout not found")
    
    payout.status = PayoutStatus.paid
    payout.transaction_id = transaction_id or f"TXN{uuid.uuid4().hex[:12].upper()}"
    payout.processed_at = datetime.now(timezone.utc)
    
    user = db.query(User).filter(User.id == payout.influencer_id).first()
    
    assignment = db.query(MissionAssignment).filter(MissionAssignment.id == payout.mission_assignment_id).first()
    mission = db.query(Mission).filter(Mission.id == assignment.mission_id).first() if assignment else None
    campaign = db.query(Campaign).filter(Campaign.id == mission.campaign_id).first() if mission else None
    
    db.commit()
    
    if user:
        email_payout_processed(
            user.email, user.full_name,
            payout.amount, campaign.name if campaign else "Campaign",
        )
    
    return {"message": "Payout processed", "transaction_id": payout.transaction_id}

# ═══ RAG KNOWLEDGE BASE ══════════════════════════════════════════════════════

# ═══ RAG KNOWLEDGE BASE ══════════════════════════════════════════════════════

from rag.chroma_store import upsert_document, query_knowledge, get_collection_stats, delete_document, list_documents

rag_router = APIRouter(prefix="/rag", tags=["RAG Knowledge Base"])

RAG_UPLOAD_DIR = "uploads/rag"
os.makedirs(RAG_UPLOAD_DIR, exist_ok=True)

ALLOWED_MIME_TYPES = {
    "application/pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "text/plain",
}

def extract_text_from_file(filepath: str, content_type: str) -> str:
    if content_type == "application/pdf":
        try:
            # pyrefly: ignore [missing-import]
            import PyPDF2
            text_parts = []
            with open(filepath, "rb") as f:
                reader = PyPDF2.PdfReader(f)
                for page in reader.pages:
                    text = page.extract_text()
                    if text:
                        text_parts.append(text.strip())
            return "\n\n".join(text_parts)
        except Exception as e:
            raise HTTPException(400, f"Failed to extract PDF text: {str(e)}")
    elif content_type == "application/vnd.openxmlformats-officedocument.wordprocessingml.document":
        try:
            # pyrefly: ignore [missing-import]
            from docx import Document as DocxDocument
            doc = DocxDocument(filepath)
            text_parts = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
            return "\n\n".join(text_parts)
        except Exception as e:
            raise HTTPException(400, f"Failed to extract DOCX text: {str(e)}")
    elif content_type == "text/plain":
        with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
            return f.read()
    raise HTTPException(400, f"Unsupported file type: {content_type}")


class RAGDocCreate(BaseModel):
    title: str
    content: str
    category: str
    campaign_id: Optional[int] = None
    brand_id: Optional[int] = None


# ── Text paste (existing) ─────────────────────────────────────────────────────

@rag_router.post("/documents")
def add_document(req: RAGDocCreate, db: Session = Depends(get_db), _: User = Depends(require_admin)):
    doc_id = f"doc_{uuid.uuid4().hex}"
    upsert_document(doc_id=doc_id, content=req.content, title=req.title, category=req.category)
    rag_doc = RAGDocument(
        doc_id=doc_id, title=req.title, category=req.category,
        content=req.content, campaign_id=req.campaign_id, brand_id=req.brand_id,
    )
    db.add(rag_doc); db.commit()
    return {"doc_id": doc_id, "message": "Document added to knowledge base"}


# ── Preview: score relevance before committing to KB ─────────────────────────

@rag_router.post("/preview")
async def preview_document_relevance(
    file: UploadFile = File(...),
    _: User = Depends(require_admin),
):
    """
    Step 1 of 2 — Upload a file; LLM auto-generates title, category,
    relevance score, verdict, summary and reason.
    Nothing is saved to DB or ChromaDB yet.
    """
    if file.content_type not in ALLOWED_MIME_TYPES:
        raise HTTPException(400, "Unsupported file. Allowed: PDF, DOCX, TXT")

    ext = os.path.splitext(file.filename)[1] if file.filename else ".bin"
    tmp_path = os.path.join(RAG_UPLOAD_DIR, f"preview_{uuid.uuid4().hex}{ext}")

    async with aiofiles.open(tmp_path, "wb") as f:
        await f.write(await file.read())

    try:
        extracted_text = extract_text_from_file(tmp_path, file.content_type)
    finally:
        os.remove(tmp_path)  # always clean up — nothing persisted

    if not extracted_text.strip():
        raise HTTPException(400, "Could not extract text. Ensure file is not image-only.")

    analysis = await score_document_relevance(content=extracted_text)

    return {
        "message": "Analysis complete. Call /rag/upload to index this document.",
        "source_file": file.filename,
        "word_count": len(extracted_text.split()),
        "extracted_text": extracted_text,
        "title": analysis["title"],
        "category": analysis["category"],
        "score": analysis["score"],
        "verdict": analysis["verdict"],
        "summary": analysis["summary"],
        "reason": analysis["reason"],
    }


# ── Final upload: index pre-extracted text from /preview ─────────────────────

class RAGUploadConfirm(BaseModel):
    title: str                        # from preview response
    category: str                     # from preview response
    extracted_text: str               # from preview response
    source_file: Optional[str] = None # from preview response
    campaign_id: Optional[int] = None

@rag_router.post("/upload")
def upload_document_file(
    req: RAGUploadConfirm,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    """
    Step 2 of 2 — Receives extracted_text from /preview and indexes it.
    No file re-upload needed.
    """
    if not req.extracted_text.strip():
        raise HTTPException(400, "extracted_text is empty")

    doc_id = f"file_{uuid.uuid4().hex}"
    upsert_document(
        doc_id=doc_id,
        content=req.extracted_text,
        title=req.title,
        category=req.category,
        metadata={
            "source_file": req.source_file or "unknown",
            "word_count": str(len(req.extracted_text.split())),
        },
    )

    rag_doc = RAGDocument(
        doc_id=doc_id, title=req.title, category=req.category,
        content=req.extracted_text[:5000], campaign_id=req.campaign_id,
    )
    db.add(rag_doc); db.commit()

    return {
        "doc_id": doc_id,
        "message": "Document indexed successfully into knowledge base",
        "word_count": len(req.extracted_text.split()),
        "source_file": req.source_file,
    }


# ── List all docs in ChromaDB ─────────────────────────────────────────────────

@rag_router.get("/documents")
def list_documents_route(_: User = Depends(require_admin)):
    return {"documents": list_documents()}


# ── Delete a doc from ChromaDB + MySQL ───────────────────────────────────────

@rag_router.delete("/documents/{doc_id}")
def delete_document_route(
    doc_id: str,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    try:
        delete_document(doc_id)
    except Exception as e:
        raise HTTPException(400, f"Delete failed: {str(e)}")
    db.query(RAGDocument).filter(RAGDocument.doc_id == doc_id).delete()
    db.commit()
    return {"message": f"Document {doc_id} deleted"}


# ── Stats & semantic search ───────────────────────────────────────────────────

@rag_router.get("/stats")
def rag_stats(_: User = Depends(require_admin)):
    return get_collection_stats()

@rag_router.post("/search")
def search_knowledge(query: str, _: User = Depends(get_current_user)):
    results = query_knowledge(query, n_results=5)
    return {"results": [
        {
            "title": r["metadata"].get("title"),
            "excerpt": r["content"][:200],
            "category": r["metadata"].get("category"),
        }
        for r in results
    ]}

# ═══ NOTIFICATIONS ═══════════════════════════════════════════════════════════

notifications_router = APIRouter(prefix="/notifications", tags=["Notifications"])

@notifications_router.get("")
def get_notifications(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    notifs = db.query(Notification).filter(Notification.user_id == current_user.id).order_by(Notification.created_at.desc()).limit(20).all()
    return [{"id": n.id, "title": n.title, "message": n.message, "type": n.type, "is_read": n.is_read, "created_at": n.created_at} for n in notifs]

@notifications_router.post("/{notif_id}/read")
def mark_read(notif_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    n = db.query(Notification).filter(Notification.id == notif_id, Notification.user_id == current_user.id).first()
    if n: n.is_read = True; db.commit()
    return {"ok": True}