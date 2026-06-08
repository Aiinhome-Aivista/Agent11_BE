"""
Real Social Media API Integration
- Instagram Graph API (Meta)
- Facebook Graph API (Meta)
- YouTube Data API v3

All functions return standardised SocialStats dicts.
"""
import re
import httpx
import logging
from typing import Optional, Dict, Any
from urllib.parse import urlparse, parse_qs
from core.config import get_settings

logger = logging.getLogger(__name__)
settings = get_settings()

# ── URL Parsers ───────────────────────────────────────────────────────────────

def parse_instagram_username(url: str) -> Optional[str]:
    """Extract username from Instagram URL or return as-is if it's a handle."""
    url = url.strip().lstrip("@")
    patterns = [
        r"instagram\.com/([A-Za-z0-9_.]+)/?",
        r"^([A-Za-z0-9_.]+)$",
    ]
    for p in patterns:
        m = re.search(p, url)
        if m:
            username = m.group(1)
            if username not in ("p", "reel", "stories", "explore", "tv"):
                return username
    return None

def parse_youtube_channel(url: str) -> Optional[Dict[str, str]]:
    """
    Returns {"type": "handle"|"channel"|"user"|"custom", "value": "..."}
    Handles all YouTube URL formats:
      https://www.youtube.com/@MrBeast
      https://www.youtube.com/channel/UCX6OQ3DkcsbYNE6H8uQQuVA
      https://www.youtube.com/c/LinusTechTips
      https://www.youtube.com/user/PewDiePie
    """
    url = url.strip()
    patterns = [
        (r"youtube\.com/@([A-Za-z0-9_.%-]+)", "handle"),
        (r"youtube\.com/channel/([A-Za-z0-9_-]+)", "channel_id"),
        (r"youtube\.com/c/([A-Za-z0-9_.%-]+)", "custom"),
        (r"youtube\.com/user/([A-Za-z0-9_.%-]+)", "user"),
        (r"^([A-Za-z0-9_.%-]+)$", "handle"),
    ]
    for pattern, ptype in patterns:
        m = re.search(pattern, url)
        if m:
            return {"type": ptype, "value": m.group(1)}
    return None

def parse_facebook_page(url: str) -> Optional[str]:
    """Extract Facebook page name or ID from URL."""
    url = url.strip()
    patterns = [
        r"facebook\.com/([A-Za-z0-9_.%-]+)/?$",
        r"fb\.com/([A-Za-z0-9_.%-]+)/?$",
        r"^([A-Za-z0-9_.%-]+)$",
    ]
    for p in patterns:
        m = re.search(p, url)
        if m:
            page = m.group(1)
            if page not in ("pages", "groups", "events", "marketplace", "watch", "share"):
                return page
    return None

# ── Instagram Graph API ───────────────────────────────────────────────────────

async def get_instagram_stats_by_token(access_token: str, ig_user_id: str) -> Dict[str, Any]:
    """
    Fetch real Instagram Business/Creator account stats using Graph API.
    Requires: instagram_business_account with access_token obtained via OAuth.
    Docs: https://developers.facebook.com/docs/instagram-api/
    """
    base = "https://graph.facebook.com/v21.0"
    fields = "id,username,name,biography,followers_count,follows_count,media_count,profile_picture_url,website"
    
    async with httpx.AsyncClient(timeout=15.0) as client:
        # Get account info
        resp = await client.get(
            f"{base}/{ig_user_id}",
            params={"fields": fields, "access_token": access_token}
        )
        resp.raise_for_status()
        data = resp.json()
        
        # Get recent media for engagement calculation
        media_resp = await client.get(
            f"{base}/{ig_user_id}/media",
            params={
                "fields": "id,like_count,comments_count,media_type,timestamp",
                "limit": 20,
                "access_token": access_token
            }
        )
        media_data = media_resp.json().get("data", [])
        
    # Calculate average engagement
    total_likes = sum(m.get("like_count", 0) for m in media_data)
    total_comments = sum(m.get("comments_count", 0) for m in media_data)
    post_count = len(media_data)
    followers = data.get("followers_count", 1)
    
    avg_likes = total_likes / post_count if post_count else 0
    avg_comments = total_comments / post_count if post_count else 0
    engagement_rate = round(((total_likes + total_comments) / (post_count * followers)) * 100, 2) if post_count and followers else 0
    
    return {
        "platform": "instagram",
        "platform_user_id": data.get("id"),
        "username": data.get("username"),
        "followers_count": data.get("followers_count", 0),
        "following_count": data.get("follows_count", 0),
        "posts_count": data.get("media_count", 0),
        "avg_likes": round(avg_likes, 1),
        "avg_comments": round(avg_comments, 1),
        "engagement_rate": engagement_rate,
        "profile_url": f"https://instagram.com/{data.get('username')}",
        "raw_api_data": data,
    }

async def get_instagram_oauth_url() -> str:
    """Generate Meta OAuth URL for Instagram login."""
    scope = "instagram_basic,instagram_manage_insights,pages_read_engagement,business_management"
    return (
        f"https://www.facebook.com/v21.0/dialog/oauth"
        f"?client_id={settings.INSTAGRAM_APP_ID}"
        f"&redirect_uri={settings.META_REDIRECT_URI}"
        f"&scope={scope}"
        f"&response_type=code"
    )

async def exchange_instagram_code(code: str) -> Dict[str, Any]:
    """Exchange OAuth code for access token + Instagram Business account."""
    async with httpx.AsyncClient(timeout=15.0) as client:
        # Step 1: Get short-lived token
        resp = await client.post(
            "https://graph.facebook.com/v21.0/oauth/access_token",
            data={
                "client_id": settings.INSTAGRAM_APP_ID,
                "client_secret": settings.INSTAGRAM_APP_SECRET,
                "redirect_uri": settings.META_REDIRECT_URI,
                "code": code,
            }
        )
        resp.raise_for_status()
        token_data = resp.json()
        short_token = token_data["access_token"]
        
        # Step 2: Exchange for long-lived token (60 days)
        ll_resp = await client.get(
            "https://graph.facebook.com/v21.0/oauth/access_token",
            params={
                "grant_type": "fb_exchange_token",
                "client_id": settings.INSTAGRAM_APP_ID,
                "client_secret": settings.INSTAGRAM_APP_SECRET,
                "fb_exchange_token": short_token,
            }
        )
        ll_data = ll_resp.json()
        long_token = ll_data.get("access_token", short_token)
        
        # Step 3: Get connected Instagram Business accounts
        me_resp = await client.get(
            "https://graph.facebook.com/v21.0/me/accounts",
            params={"access_token": long_token, "fields": "id,name,instagram_business_account"}
        )
        pages = me_resp.json().get("data", [])
        
        ig_accounts = []
        for page in pages:
            if "instagram_business_account" in page:
                ig_accounts.append({
                    "page_id": page["id"],
                    "page_name": page["name"],
                    "ig_user_id": page["instagram_business_account"]["id"],
                    "access_token": long_token,
                })
        
        return {
            "access_token": long_token,
            "expires_in": ll_data.get("expires_in", 5183944),
            "instagram_accounts": ig_accounts,
        }

# ── YouTube Data API v3 ───────────────────────────────────────────────────────

async def get_youtube_stats(url: str) -> Dict[str, Any]:
    """
    Fetch real YouTube channel stats from URL.
    Uses YouTube Data API v3 (API key only — no OAuth needed for public data).
    """
    if not settings.YOUTUBE_API_KEY:
        raise ValueError("YOUTUBE_API_KEY not configured in .env")
    
    parsed = parse_youtube_channel(url)
    if not parsed:
        raise ValueError(f"Could not parse YouTube URL: {url}")
    
    base = "https://www.googleapis.com/youtube/v3"
    key = settings.YOUTUBE_API_KEY
    
    async with httpx.AsyncClient(timeout=15.0) as client:
        channel_id = None
        
        if parsed["type"] == "channel_id":
            channel_id = parsed["value"]
        elif parsed["type"] in ("handle", "custom", "user"):
            # Resolve handle/username to channel ID
            if parsed["type"] == "user":
                search_resp = await client.get(
                    f"{base}/channels",
                    params={"part": "id,snippet", "forUsername": parsed["value"], "key": key}
                )
            else:
                # Use search for handles and custom URLs
                search_resp = await client.get(
                    f"{base}/search",
                    params={
                        "part": "snippet",
                        "q": parsed["value"],
                        "type": "channel",
                        "maxResults": 1,
                        "key": key,
                    }
                )
                search_data = search_resp.json()
                items = search_data.get("items", [])
                if items:
                    channel_id = items[0]["snippet"]["channelId"]
                else:
                    raise ValueError(f"YouTube channel not found for: {url}")
            
            if parsed["type"] == "user":
                ch_data = search_resp.json()
                items = ch_data.get("items", [])
                if items:
                    channel_id = items[0]["id"]
        
        if not channel_id:
            raise ValueError(f"Could not resolve YouTube channel ID for: {url}")
        
        # Fetch channel statistics
        stats_resp = await client.get(
            f"{base}/channels",
            params={
                "part": "snippet,statistics,brandingSettings",
                "id": channel_id,
                "key": key,
            }
        )
        stats_resp.raise_for_status()
        ch_data = stats_resp.json()
        
        items = ch_data.get("items", [])
        if not items:
            raise ValueError(f"YouTube channel not found: {channel_id}")
        
        ch = items[0]
        stats = ch.get("statistics", {})
        snippet = ch.get("snippet", {})
        
        subscribers = int(stats.get("subscriberCount", 0))
        videos = int(stats.get("videoCount", 0))
        total_views = int(stats.get("viewCount", 0))
        avg_views = total_views / videos if videos else 0
        
        # Fetch recent videos for engagement
        videos_resp = await client.get(
            f"{base}/search",
            params={
                "part": "id",
                "channelId": channel_id,
                "order": "date",
                "maxResults": 10,
                "type": "video",
                "key": key,
            }
        )
        video_ids = [i["id"]["videoId"] for i in videos_resp.json().get("items", [])]
        
        avg_likes = 0
        avg_comments = 0
        if video_ids:
            vids_resp = await client.get(
                f"{base}/videos",
                params={
                    "part": "statistics",
                    "id": ",".join(video_ids),
                    "key": key,
                }
            )
            vids = vids_resp.json().get("items", [])
            if vids:
                avg_likes = sum(int(v["statistics"].get("likeCount", 0)) for v in vids) / len(vids)
                avg_comments = sum(int(v["statistics"].get("commentCount", 0)) for v in vids) / len(vids)
                avg_views = sum(int(v["statistics"].get("viewCount", 0)) for v in vids) / len(vids)
        
        engagement_rate = round(((avg_likes + avg_comments) / avg_views * 100), 2) if avg_views else 0
        
    return {
        "platform": "youtube",
        "platform_user_id": channel_id,
        "username": snippet.get("customUrl", snippet.get("title", "")),
        "channel_name": snippet.get("title"),
        "description": snippet.get("description", "")[:500],
        "subscribers_count": subscribers,
        "followers_count": subscribers,  # alias for uniform interface
        "posts_count": videos,
        "total_views": total_views,
        "avg_views": round(avg_views, 0),
        "avg_likes": round(avg_likes, 1),
        "avg_comments": round(avg_comments, 1),
        "engagement_rate": engagement_rate,
        "profile_url": f"https://youtube.com/channel/{channel_id}",
        "thumbnail": snippet.get("thumbnails", {}).get("high", {}).get("url"),
        "raw_api_data": ch,
    }

# ── Facebook Graph API ────────────────────────────────────────────────────────

async def get_facebook_page_stats(page_identifier: str, access_token: str) -> Dict[str, Any]:
    """
    Fetch real Facebook Page stats.
    Requires page access token (obtained via OAuth or Page Token).
    page_identifier: page ID or username
    """
    base = "https://graph.facebook.com/v21.0"
    fields = "id,name,username,fan_count,followers_count,talking_about_count,category,description,picture"
    
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.get(
            f"{base}/{page_identifier}",
            params={"fields": fields, "access_token": access_token}
        )
        resp.raise_for_status()
        data = resp.json()
        
        # Get recent posts for engagement
        posts_resp = await client.get(
            f"{base}/{page_identifier}/posts",
            params={
                "fields": "id,message,likes.summary(true),comments.summary(true),shares",
                "limit": 20,
                "access_token": access_token,
            }
        )
        posts = posts_resp.json().get("data", [])
    
    followers = data.get("fan_count", data.get("followers_count", 1))
    total_likes = sum(p.get("likes", {}).get("summary", {}).get("total_count", 0) for p in posts)
    total_comments = sum(p.get("comments", {}).get("summary", {}).get("total_count", 0) for p in posts)
    post_count = len(posts)
    
    avg_likes = total_likes / post_count if post_count else 0
    avg_comments = total_comments / post_count if post_count else 0
    engagement_rate = round(((total_likes + total_comments) / (post_count * followers)) * 100, 2) if post_count and followers else 0
    
    return {
        "platform": "facebook",
        "platform_user_id": data.get("id"),
        "username": data.get("username", data.get("name")),
        "page_name": data.get("name"),
        "followers_count": followers,
        "posts_count": post_count,
        "avg_likes": round(avg_likes, 1),
        "avg_comments": round(avg_comments, 1),
        "engagement_rate": engagement_rate,
        "talking_about": data.get("talking_about_count", 0),
        "profile_url": f"https://facebook.com/{page_identifier}",
        "raw_api_data": data,
    }

# ── Fraud Detection Logic ─────────────────────────────────────────────────────

def calculate_fraud_score(stats: Dict[str, Any]) -> int:
    """
    Calculate fraud score 0–100 based on real stats.
    Higher score = more suspicious.
    """
    score = 0
    followers = stats.get("followers_count", 0)
    engagement = stats.get("engagement_rate", 0)
    
    # Engagement anomaly (too high or suspiciously low)
    if followers > 10000:
        if engagement < 0.5:
            score += 30  # Very low engagement for follower count
        elif engagement > 25:
            score += 20  # Suspiciously high
    
    # Follower/following ratio (buying followers)
    following = stats.get("following_count", 0)
    if following > 0 and followers > 0:
        ratio = followers / following
        if ratio < 0.5 and followers > 50000:
            score += 25  # Following many, few follow back
    
    # Low post count relative to followers (bought followers)
    posts = stats.get("posts_count", 0)
    if followers > 100000 and posts < 20:
        score += 20
    
    # Very new accounts with high followers
    # (would need account_age — scored 0 if unknown)
    
    return min(score, 100)
