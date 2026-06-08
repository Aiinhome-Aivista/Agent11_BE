import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from typing import Optional
from core.config import get_settings
import logging

logger = logging.getLogger(__name__)
settings = get_settings()

def send_email(to: str, subject: str, body_html: str, body_text: Optional[str] = None):
    if not settings.SMTP_USER or not settings.SMTP_PASS:
        logger.warning("SMTP not configured — skipping email to %s", to)
        return False
    try:
        msg = MIMEMultipart("alternative")
        msg["Subject"] = subject
        msg["From"] = f"{settings.SMTP_FROM_NAME} <{settings.SMTP_USER}>"
        msg["To"] = to
        if body_text:
            msg.attach(MIMEText(body_text, "plain"))
        msg.attach(MIMEText(body_html, "html"))
        with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT) as server:
            server.ehlo()
            server.starttls()
            server.login(settings.SMTP_USER, settings.SMTP_PASS)
            server.sendmail(settings.SMTP_USER, to, msg.as_string())
        logger.info("Email sent to %s: %s", to, subject)
        return True
    except Exception as e:
        logger.error("Email failed to %s: %s", to, str(e))
        return False

# ── Pre-built email templates ──────────────────────────────────────────────────


def email_kyc_submitted_admin(admin_email: str, influencer_name: str, influencer_email: str, doc_type: str):
    return send_email(
        admin_email, f"📋 New KYC Submission — {influencer_name}",
        f"""<h2>New KYC Document Submitted</h2>
        <p>An influencer has submitted a KYC document for review.</p>
        <table style="border-collapse:collapse;width:100%">
          <tr><td style="padding:6px 12px;color:#aaa">Name</td><td style="padding:6px 12px"><strong>{influencer_name}</strong></td></tr>
          <tr><td style="padding:6px 12px;color:#aaa">Email</td><td style="padding:6px 12px">{influencer_email}</td></tr>
          <tr><td style="padding:6px 12px;color:#aaa">Document</td><td style="padding:6px 12px"><strong>{doc_type.upper()}</strong></td></tr>
        </table>
        <p style="margin-top:16px"><a href="{settings.FRONTEND_URL}/admin/kyc" style="background:#6366f1;color:#fff;padding:10px 20px;border-radius:8px;text-decoration:none">Review KYC →</a></p>"""
    )

def email_kyc_approved(to: str, name: str):
    return send_email(
        to, "✅ Your KYC has been Approved — InfluenceAI",
        f"""<h2>KYC Approved!</h2><p>Hi {name},</p>
        <p>Your KYC documents have been verified. You're now eligible to receive payouts.</p>
        <p><a href="{settings.FRONTEND_URL}/dashboard">Go to Dashboard →</a></p>"""
    )

def email_kyc_rejected(to: str, name: str, reason: str):
    return send_email(
        to, "❌ KYC Verification Failed — Action Required",
        f"""<h2>KYC Rejected</h2><p>Hi {name},</p>
        <p>Reason: <strong>{reason}</strong></p>
        <p>Please re-upload correct documents.</p>
        <p><a href="{settings.FRONTEND_URL}/kyc">Re-submit KYC →</a></p>"""
    )

def email_payout_processed(to: str, name: str, amount: float, campaign: str):
    return send_email(
        to, f"💸 Payout of ₹{amount:,.0f} Processed — {campaign}",
        f"""<h2>Payout Processed!</h2><p>Hi {name},</p>
        <p>₹{amount:,.0f} has been transferred for campaign <strong>{campaign}</strong>.</p>
        <p>Allow 2–3 business days for the amount to reflect in your account.</p>"""
    )

def email_new_mission(to: str, name: str, mission: str, reward: float, deadline: str):
    return send_email(
        to, f"🎯 New Mission: {mission}",
        f"""<h2>New Mission Assigned!</h2><p>Hi {name},</p>
        <p>You've been assigned: <strong>{mission}</strong></p>
        <p>Reward: <strong>₹{reward:,.0f}</strong> | Deadline: <strong>{deadline}</strong></p>
        <p><a href="{settings.FRONTEND_URL}/missions">View Mission →</a></p>"""
    )

def email_fraud_alert(to: str, influencer_name: str, score: int):
    return send_email(
        to, f"⚠️ Fraud Alert: {influencer_name} scored {score}/100",
        f"""<h2>Fraud Alert</h2>
        <p>Influencer <strong>{influencer_name}</strong> has a high fraud score of <strong>{score}/100</strong>.</p>
        <p>Review immediately before processing payments.</p>
        <p><a href="{settings.FRONTEND_URL}/admin/fraud">Review →</a></p>"""
    )
