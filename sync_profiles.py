import sys
import os

sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from core.database import SessionLocal
from models.user import InfluencerProfile, SocialAccount

def sync_profiles():
    db = SessionLocal()
    try:
        profiles = db.query(InfluencerProfile).all()
        for profile in profiles:
            socials = db.query(SocialAccount).filter(SocialAccount.user_id == profile.user_id).all()
            
            total_followers = sum(s.followers_count or 0 for s in socials)
            rates = [s.engagement_rate for s in socials if s.engagement_rate is not None]
            avg_engagement = sum(rates) / len(rates) if rates else 0.0
            
            profile.total_followers = total_followers
            profile.avg_engagement_rate = avg_engagement
            
        db.commit()
        print(f"Successfully synced {len(profiles)} profiles.")
    except Exception as e:
        db.rollback()
        print(f"Error: {e}")
    finally:
        db.close()

if __name__ == "__main__":
    sync_profiles()
