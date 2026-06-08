"""
MySQL Tables — InfluenceAI Platform
All tables with relationships, indexes, and constraints.
"""
from sqlalchemy import (
    Column, Integer, String, Float, Text, Boolean, DateTime,
    Enum, ForeignKey, JSON, BigInteger, Index
)
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from core.database import Base
import enum

# ── Enums ──────────────────────────────────────────────────────────────────────

class UserRole(str, enum.Enum):
    admin = "admin"
    influencer = "influencer"
    brand = "brand"

class KYCStatus(str, enum.Enum):
    not_submitted = "not_submitted"
    pending = "pending"
    approved = "approved"
    rejected = "rejected"

class CampaignStatus(str, enum.Enum):
    draft = "draft"
    active = "active"
    paused = "paused"
    completed = "completed"

class MissionStatus(str, enum.Enum):
    assigned = "assigned"
    in_progress = "in_progress"
    submitted = "submitted"
    approved = "approved"
    rejected = "rejected"

class PayoutStatus(str, enum.Enum):
    pending = "pending"
    processing = "processing"
    paid = "paid"
    failed = "failed"

class SocialPlatform(str, enum.Enum):
    instagram = "instagram"
    facebook = "facebook"
    youtube = "youtube"

# ── Users ──────────────────────────────────────────────────────────────────────

class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    email = Column(String(255), unique=True, nullable=False, index=True)
    hashed_password = Column(String(255), nullable=False)
    full_name = Column(String(255), nullable=False)
    role = Column(Enum(UserRole), default=UserRole.influencer, nullable=False)
    is_active = Column(Boolean, default=True)
    profile_pic = Column(Text, nullable=True)
    # ── KYC file encryption: per-user salt used with the influencer password
    #    (via PBKDF2) to derive the Fernet key that encrypts uploaded KYC files. ──
    kyc_encryption_salt = Column(String(64), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    # Relationships
    influencer_profile = relationship(
        "InfluencerProfile",
        back_populates="user",
        uselist=False
    )

    social_accounts = relationship(
        "SocialAccount",
        back_populates="user"
    )

    chat_history = relationship(
        "ChatHistory",
        back_populates="user"
    )

    kyc_documents = relationship(
        "KYCDocument",
        back_populates="user",
        foreign_keys="KYCDocument.user_id"
    )

    missions = relationship(
        "MissionAssignment",
        back_populates="influencer",
        foreign_keys="MissionAssignment.influencer_id"
    )

    payouts = relationship(
        "Payout",
        back_populates="influencer"
    )

# ── Influencer Profile ─────────────────────────────────────────────────────────

class InfluencerProfile(Base):
    __tablename__ = "influencer_profiles"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), unique=True)
    # Legacy single-niche column (kept for backward compatibility); new code
    # should read/write the `niches` JSON column below which holds a list.
    niche = Column(String(100), nullable=True)
    niches = Column(JSON, nullable=True)  # list[str] e.g. ["fashion","beauty"]
    bio = Column(Text, nullable=True)
    city = Column(String(100), nullable=True)
    country = Column(String(100), default="India")
    language = Column(String(50), default="English")

    total_followers = Column(BigInteger, default=0)
    avg_engagement_rate = Column(Float, default=0.0)
    fraud_score = Column(Integer, default=0)
    roi_score = Column(Float, default=0.0)
    kyc_status = Column(Enum(KYCStatus), default=KYCStatus.not_submitted)
    last_stats_refresh = Column(DateTime(timezone=True), nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    user = relationship("User", back_populates="influencer_profile")

# ── Social Accounts ────────────────────────────────────────────────────────────

class SocialAccount(Base):
    __tablename__ = "social_accounts"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"))
    platform = Column(Enum(SocialPlatform), nullable=False)

    platform_user_id = Column(String(255), nullable=True)
    username = Column(String(255), nullable=True)
    profile_url = Column(Text, nullable=True)

    access_token = Column(Text, nullable=True)
    refresh_token = Column(Text, nullable=True)
    token_expires_at = Column(DateTime(timezone=True), nullable=True)

    followers_count = Column(BigInteger, default=0)
    following_count = Column(BigInteger, default=0)
    posts_count = Column(Integer, default=0)
    avg_likes = Column(Float, default=0.0)
    avg_comments = Column(Float, default=0.0)
    avg_views = Column(Float, default=0.0)
    engagement_rate = Column(Float, default=0.0)
    subscribers_count = Column(BigInteger, default=0)

    raw_api_data = Column(JSON, nullable=True)
    last_synced_at = Column(DateTime(timezone=True), nullable=True)

    is_verified = Column(Boolean, default=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    user = relationship("User", back_populates="social_accounts")

    __table_args__ = (
        Index("idx_social_user_platform", "user_id", "platform"),
    )

# ── KYC Documents ──────────────────────────────────────────────────────────────

class KYCDocument(Base):
    __tablename__ = "kyc_documents"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"))
    doc_type = Column(String(50), nullable=False)
    file_path = Column(Text, nullable=False)
    status = Column(Enum(KYCStatus), default=KYCStatus.pending)
    rejection_reason = Column(Text, nullable=True)   # only once
    rejected_at = Column(DateTime(timezone=True), nullable=True)
    safe_score = Column(Float, nullable=True)
    safe_score_reason = Column(Text, nullable=True)
    verified_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    verified_at = Column(DateTime(timezone=True), nullable=True)
    uploaded_at = Column(DateTime(timezone=True), server_default=func.now())

    user = relationship("User", back_populates="kyc_documents", foreign_keys=[user_id])
    verifier = relationship("User", foreign_keys=[verified_by])

# ── Brands ─────────────────────────────────────────────────────────────────────

class Brand(Base):
    __tablename__ = "brands"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(255), nullable=False)
    logo_url = Column(Text, nullable=True)
    industry = Column(String(100), nullable=True)
    contact_email = Column(String(255), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    campaigns = relationship("Campaign", back_populates="brand")

# ── Campaigns ──────────────────────────────────────────────────────────────────

class Campaign(Base):
    __tablename__ = "campaigns"

    id = Column(Integer, primary_key=True, index=True)
    brand_id = Column(Integer, ForeignKey("brands.id"), nullable=True)
    created_by = Column(Integer, ForeignKey("users.id"))

    name = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    niche_target = Column(String(100), nullable=True)
    budget = Column(Float, default=0.0)

    status = Column(Enum(CampaignStatus), default=CampaignStatus.draft)

    start_date = Column(DateTime(timezone=True), nullable=True)
    end_date = Column(DateTime(timezone=True), nullable=True)

    target_platforms = Column(JSON, nullable=True)
    min_followers = Column(BigInteger, default=10000)
    min_engagement = Column(Float, default=2.0)

    hashtags = Column(JSON, nullable=True)
    deliverables = Column(Text, nullable=True)

    predicted_roi = Column(Float, nullable=True)
    actual_roi = Column(Float, nullable=True)
    total_reach = Column(BigInteger, default=0)
    total_impressions = Column(BigInteger, default=0)

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    brand = relationship("Brand", back_populates="campaigns")

    missions = relationship(
        "Mission",
        back_populates="campaign"
    )

# ── Missions ───────────────────────────────────────────────────────────────────

class Mission(Base):
    __tablename__ = "missions"

    id = Column(Integer, primary_key=True, index=True)

    campaign_id = Column(
        Integer,
        ForeignKey("campaigns.id", ondelete="CASCADE")
    )

    title = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    content_type = Column(String(100), nullable=True)

    # Legacy single-platform (kept for backward compatibility). New code uses
    # the `platforms` JSON list so a mission can target multiple platforms.
    platform = Column(Enum(SocialPlatform), nullable=True)
    platforms = Column(JSON, nullable=True)  # e.g. ["instagram","youtube"]
    territory = Column(String(255), nullable=True)

    reward_amount = Column(Float, default=0.0)
    deadline = Column(DateTime(timezone=True), nullable=True)

    requirements = Column(JSON, nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now())

    campaign = relationship(
        "Campaign",
        back_populates="missions"
    )

    assignments = relationship(
        "MissionAssignment",
        back_populates="mission"
    )

# ── Mission Assignments ────────────────────────────────────────────────────────

class MissionAssignment(Base):
    __tablename__ = "mission_assignments"

    id = Column(Integer, primary_key=True, index=True)

    mission_id = Column(
        Integer,
        ForeignKey("missions.id", ondelete="CASCADE")
    )

    influencer_id = Column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE")
    )

    status = Column(
        Enum(MissionStatus),
        default=MissionStatus.assigned
    )

    submission_url = Column(Text, nullable=True)
    # New: per-platform submission URLs when a mission targets multiple
    # platforms. Shape: { "instagram": "https://...", "youtube": "..." }
    submission_urls = Column(JSON, nullable=True)
    submission_notes = Column(Text, nullable=True)

    approved_by = Column(
        Integer,
        ForeignKey("users.id"),
        nullable=True
    )

    approved_at = Column(DateTime(timezone=True), nullable=True)
    rejection_reason = Column(Text, nullable=True)

    post_likes = Column(BigInteger, default=0)
    post_comments = Column(BigInteger, default=0)
    post_views = Column(BigInteger, default=0)
    post_shares = Column(BigInteger, default=0)
    post_reach = Column(BigInteger, default=0)

    assigned_at = Column(DateTime(timezone=True), server_default=func.now())
    submitted_at = Column(DateTime(timezone=True), nullable=True)

    mission = relationship(
        "Mission",
        back_populates="assignments"
    )

    influencer = relationship(
        "User",
        back_populates="missions",
        foreign_keys=[influencer_id]
    )

    approver = relationship(
        "User",
        foreign_keys=[approved_by]
    )

# ── Payouts ────────────────────────────────────────────────────────────────────

class Payout(Base):
    __tablename__ = "payouts"

    id = Column(Integer, primary_key=True, index=True)

    influencer_id = Column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE")
    )

    mission_assignment_id = Column(
        Integer,
        ForeignKey("mission_assignments.id"),
        nullable=True
    )

    amount = Column(Float, nullable=False)

    status = Column(
        Enum(PayoutStatus),
        default=PayoutStatus.pending
    )

    payment_method = Column(String(50), default="bank_transfer")
    transaction_id = Column(String(255), nullable=True)
    notes = Column(Text, nullable=True)

    processed_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    influencer = relationship(
        "User",
        back_populates="payouts"
    )

# ── Chat History ───────────────────────────────────────────────────────────────

class ChatHistory(Base):
    __tablename__ = "chat_history"

    id = Column(Integer, primary_key=True, index=True)

    user_id = Column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE")
    )

    session_id = Column(String(100), nullable=True, index=True)

    user_message = Column(Text, nullable=False)
    ai_response = Column(Text, nullable=False)

    sources_used = Column(JSON, nullable=True)

    model_used = Column(
        String(100),
        default="mistral-large-latest"
    )

    tokens_used = Column(Integer, default=0)

    created_at = Column(DateTime(timezone=True), server_default=func.now())

    user = relationship(
        "User",
        back_populates="chat_history"
    )

# ── RAG Documents ──────────────────────────────────────────────────────────────

class RAGDocument(Base):
    __tablename__ = "rag_documents"

    id = Column(Integer, primary_key=True, index=True)

    doc_id = Column(String(255), unique=True, index=True)

    title = Column(String(500), nullable=False)
    category = Column(String(100), nullable=True)
    content = Column(Text, nullable=False)

    campaign_id = Column(
        Integer,
        ForeignKey("campaigns.id"),
        nullable=True
    )

    brand_id = Column(
        Integer,
        ForeignKey("brands.id"),
        nullable=True
    )

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

# ── Notifications ──────────────────────────────────────────────────────────────

class Notification(Base):
    __tablename__ = "notifications"

    id = Column(Integer, primary_key=True, index=True)

    user_id = Column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True
    )

    title = Column(String(255), nullable=False)
    message = Column(Text, nullable=False)

    type = Column(String(50), nullable=True)

    is_read = Column(Boolean, default=False)

    link = Column(String(500), nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now())