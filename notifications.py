"""Multi-channel instant notifications for AgroScout.

Supported free & instant channels:
  1. Telegram Bot       (free forever, instant photo + EN/Urdu caption)
  2. ntfy.sh Push       (zero-account instant mobile/desktop push + heatmap)
  3. Email via SMTP     (Gmail App Password or any SMTP server, HTML + JPG attachment)
  4. Discord / Webhook  (rich Discord embed + JPG, or generic JSON webhook for Slack/Zapier/Make)
  5. WhatsApp Cloud API (Meta Graph API v21.0, preserved from original AgroScout)

Each function accepts explicit credentials from the web UI or falls back to environment variables.
"""
import json
import os
import smtplib
import time
from email.message import EmailMessage
from pathlib import Path

import requests

GRAPH = "https://graph.facebook.com/v21.0"


# ------------------------------------------------------------------ formatting
def format_scan_alert(row: dict) -> tuple[str, str, str, str]:
    """Build (title, text_en, text_ur, priority) for a single scanned frame."""
    idx = row.get("idx", "?")
    health = row.get("health")
    moisture = row.get("moisture")
    p_stat = row.get("plant_status", "-")
    s_stat = row.get("soil_status", "-")
    src = row.get("source", "scan")

    is_urgent = str(s_stat).startswith("DRY") or p_stat == "POOR"
    priority = "high" if is_urgent else "default"
    prefix = "ALERT" if is_urgent else "Scan OK"
    title = f"AgroScout {prefix} - Point #{idx}"

    h_str = f"{health}/100 ({p_stat})" if health is not None else p_stat
    m_str = f"{moisture}% ({s_stat})" if moisture is not None else s_stat
    text_en = (
        f"AgroScout Scan #{idx} ({src})\n"
        f"Crop Health: {h_str}\n"
        f"Soil Moisture: {m_str}\n"
        f"Action: {'Irrigate / inspect field soon.' if is_urgent else 'Field conditions look stable.'}"
    )
    text_ur = (
        f"ایگرو اسکاؤٹ اسکین #{idx}\n"
        f"فصل کی صحت: {h_str}\n"
        f"مٹی کی نمی: {m_str}\n"
        f"{'فوری توجہ: مٹی خشک یا پودے کمزور ہیں۔' if is_urgent else 'کھیت کی حالت تسلی بخش ہے۔'}"
    )
    return title, text_en, text_ur, priority


def combine_caption(text_en: str, text_ur: str = "", limit: int = 1000) -> str:
    parts = [p.strip() for p in (text_en, text_ur) if p and p.strip()]
    return "\n\n".join(parts)[:limit]


# ------------------------------------------------------------------ 1. Telegram
def send_telegram(text: str, image_path: str | None = None,
                  bot_token: str | None = None, chat_id: str | None = None) -> dict:
    token = (bot_token or os.getenv("TELEGRAM_BOT_TOKEN", "")).strip()
    cid = (chat_id or os.getenv("TELEGRAM_CHAT_ID", "")).strip()
    if not token or not cid:
        raise ValueError("Telegram requires bot_token and chat_id.")
    base = f"https://api.telegram.org/bot{token}"
    if image_path and Path(image_path).exists():
        with open(image_path, "rb") as fh:
            r = requests.post(
                f"{base}/sendPhoto",
                data={"chat_id": cid, "caption": text[:1024]},
                files={"photo": ("agroscout_map.jpg", fh, "image/jpeg")},
                timeout=20,
            )
    else:
        r = requests.post(
            f"{base}/sendMessage",
            json={"chat_id": cid, "text": text[:4096]},
            timeout=20,
        )
    r.raise_for_status()
    return r.json()


# ------------------------------------------------------------------ 2. ntfy.sh
def _ntfy_request_with_retry(method: str, url: str, data: bytes, headers: dict, timeout: int, retries: int = 3):
    last_err = None
    req_headers = {**headers, "Connection": "close"}
    for attempt in range(retries):
        try:
            r = requests.request(method, url, data=data, headers=req_headers, timeout=timeout)
            r.raise_for_status()
            return r
        except requests.exceptions.RequestException as e:
            last_err = e
            if attempt < retries - 1:
                time.sleep(0.5 * (attempt + 1))
    raise last_err


def send_ntfy(title: str, text: str, image_path: str | None = None,
              topic: str | None = None, server: str | None = None,
              priority: str = "default") -> dict:
    top = (topic or os.getenv("NTFY_TOPIC", "")).strip().lstrip("/")
    srv = (server or os.getenv("NTFY_SERVER", "https://ntfy.sh")).strip().rstrip("/")
    if not top:
        raise ValueError("ntfy requires a topic name (e.g. agroscout-myfarm).")
    url = f"{srv}/{top}"
    tags = "warning,droplet" if priority == "high" else "seedling,white_check_mark"
    headers = {
        "Title": title.encode("ascii", errors="ignore").decode("ascii") or "AgroScout Alert",
        "Priority": priority,
        "Tags": tags,
    }
    _ntfy_request_with_retry("POST", url, text.encode("utf-8"), headers, timeout=15)

    image_warning = None
    if image_path and Path(image_path).exists():
        time.sleep(0.3)
        img_headers = {
            "Title": f"{headers['Title']} (Heatmap)",
            "Filename": "agroscout_heatmap.jpg",
            "Priority": "default",
            "Tags": "camera",
        }
        try:
            _ntfy_request_with_retry("PUT", url, Path(image_path).read_bytes(), img_headers, timeout=25)
        except Exception as e:
            image_warning = f"Text sent, but heatmap attachment failed: {e}"
    out = {"topic": top, "server": srv}
    if image_warning:
        out["image_warning"] = image_warning
    return out


# ------------------------------------------------------------------ 3. Email (SMTP)
def send_email(subject: str, text_en: str, text_ur: str = "", image_path: str | None = None,
               smtp_host: str | None = None, smtp_port: int | str | None = None,
               smtp_user: str | None = None, smtp_pass: str | None = None,
               to_addr: str | None = None) -> dict:
    host = (smtp_host or os.getenv("SMTP_HOST", "smtp.gmail.com")).strip()
    port = int(smtp_port or os.getenv("SMTP_PORT", 587))
    user = (smtp_user or os.getenv("SMTP_USER", "")).strip()
    pwd = (smtp_pass or os.getenv("SMTP_PASS", "")).strip()
    recipient = (to_addr or os.getenv("SMTP_TO", "")).strip()
    if not all((host, user, pwd, recipient)):
        raise ValueError("Email requires SMTP host, username, app password, and recipient email.")

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = user
    msg["To"] = recipient
    plain = combine_caption(text_en, text_ur, limit=8000)
    msg.set_content(plain)

    html_en = text_en.replace("\n", "<br>")
    html_ur = text_ur.replace("\n", "<br>")
    html = f"""
    <div style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; max-width: 600px; margin: 0 auto; color: #0f172a;">
      <div style="background: #059669; color: white; padding: 16px 20px; border-radius: 10px 10px 0 0;">
        <h2 style="margin: 0; font-size: 18px;">🌱 {subject}</h2>
      </div>
      <div style="border: 1px solid #e2e8f0; border-top: none; padding: 20px; border-radius: 0 0 10px 10px;">
        <p style="line-height: 1.6; margin-top: 0;">{html_en}</p>
        {f'<hr style="border:none;border-top:1px solid #e2e8f0;margin:16px 0;"><p dir="rtl" style="line-height:1.9;font-size:16px;text-align:right;">{html_ur}</p>' if html_ur else ''}
      </div>
    </div>
    """
    msg.add_alternative(html, subtype="html")

    if image_path and Path(image_path).exists():
        img_bytes = Path(image_path).read_bytes()
        msg.add_attachment(img_bytes, maintype="image", subtype="jpeg", filename="agroscout_heatmap.jpg")

    if port == 465:
        with smtplib.SMTP_SSL(host, port, timeout=20) as srv:
            srv.login(user, pwd)
            srv.send_message(msg)
    else:
        with smtplib.SMTP(host, port, timeout=20) as srv:
            srv.starttls()
            srv.login(user, pwd)
            srv.send_message(msg)
    return {"to": recipient, "host": host}


# ------------------------------------------------------------------ 4. Discord / Generic Webhook
def send_webhook(title: str, text: str, image_path: str | None = None,
                 webhook_url: str | None = None, payload: dict | None = None,
                 priority: str = "default") -> dict:
    url = (webhook_url or os.getenv("WEBHOOK_URL", "")).strip()
    if not url:
        raise ValueError("Webhook requires a webhook URL.")

    is_discord = "discord.com/api/webhooks" in url or "discordapp.com/api/webhooks" in url
    if is_discord:
        color = 0xDC2626 if priority == "high" else 0x059669
        embed = {"title": f"🌱 {title}", "description": text[:4000], "color": color}
        if image_path and Path(image_path).exists():
            embed["image"] = {"url": "attachment://agroscout_map.jpg"}
            with open(image_path, "rb") as fh:
                r = requests.post(
                    url,
                    data={"payload_json": json.dumps({"embeds": [embed]})},
                    files={"files[0]": ("agroscout_map.jpg", fh, "image/jpeg")},
                    timeout=20,
                )
        else:
            r = requests.post(url, json={"embeds": [embed]}, timeout=20)
        r.raise_for_status()
        return {"status": r.status_code, "type": "discord"}

    body = {
        "title": title,
        "text": f"{title}\n\n{text}",
        "priority": priority,
        "data": payload or {},
    }
    r = requests.post(url, json=body, timeout=20)
    r.raise_for_status()
    return {"status": r.status_code, "type": "generic"}


# ------------------------------------------------------------------ 5. WhatsApp Cloud API
def wa_configured(token=None, phone_id=None, recipient=None) -> bool:
    return all((
        (token or os.getenv("WA_TOKEN", "")).strip(),
        (phone_id or os.getenv("WA_PHONE_ID", "")).strip(),
        (recipient or os.getenv("WA_TO", "")).strip(),
    ))


def send_whatsapp(text: str, image_path: str | None = None,
                  token: str | None = None, phone_id: str | None = None,
                  recipient: str | None = None) -> dict:
    tok = (token or os.getenv("WA_TOKEN", "")).strip()
    pid = (phone_id or os.getenv("WA_PHONE_ID", "")).strip()
    to = (recipient or os.getenv("WA_TO", "")).strip()
    if not all((tok, pid, to)):
        raise ValueError("WhatsApp requires access token, phone number ID, and recipient number.")
    h = {"Authorization": f"Bearer {tok}"}
    if image_path and Path(image_path).exists():
        with open(image_path, "rb") as fh:
            r = requests.post(
                f"{GRAPH}/{pid}/media",
                headers=h,
                data={"messaging_product": "whatsapp"},
                files={"file": ("report.jpg", fh, "image/jpeg")},
                timeout=20,
            )
        r.raise_for_status()
        body = {
            "messaging_product": "whatsapp",
            "to": to,
            "type": "image",
            "image": {"id": r.json()["id"], "caption": text[:1000]},
        }
    else:
        body = {
            "messaging_product": "whatsapp",
            "to": to,
            "type": "text",
            "text": {"body": text[:3500]},
        }
    r = requests.post(f"{GRAPH}/{pid}/messages", headers=h, json=body, timeout=20)
    r.raise_for_status()
    return r.json()


# ------------------------------------------------------------------ Dispatcher
def dispatch_notifications(channels_cfg: dict, title: str, text_en: str, text_ur: str = "",
                           image_path: str | None = None, priority: str = "default",
                           payload: dict | None = None) -> dict:
    """Send a notification to every enabled channel in channels_cfg.

    Returns {channel_name: {"ok": bool, "ms": int, "detail": str}}.
    """
    results = {}
    caption = combine_caption(text_en, text_ur, limit=1000)

    def _run(name, fn):
        t0 = time.perf_counter()
        try:
            fn()
            results[name] = {"ok": True, "ms": round((time.perf_counter() - t0) * 1000), "detail": "Sent"}
        except Exception as e:
            results[name] = {"ok": False, "ms": round((time.perf_counter() - t0) * 1000), "detail": str(e)}

    tg = channels_cfg.get("telegram") or {}
    if tg.get("enabled"):
        _run("telegram", lambda: send_telegram(caption, image_path, tg.get("bot_token"), tg.get("chat_id")))

    ntfy = channels_cfg.get("ntfy") or {}
    if ntfy.get("enabled"):
        _run("ntfy", lambda: send_ntfy(title, caption, image_path, ntfy.get("topic"), ntfy.get("server"), priority))

    em = channels_cfg.get("email") or {}
    if em.get("enabled"):
        _run("email", lambda: send_email(
            title, text_en, text_ur, image_path,
            em.get("smtp_host"), em.get("smtp_port"), em.get("smtp_user"), em.get("smtp_pass"), em.get("to_addr"),
        ))

    wh = channels_cfg.get("webhook") or {}
    if wh.get("enabled"):
        _run("webhook", lambda: send_webhook(title, caption, image_path, wh.get("url"), payload, priority))

    wa = channels_cfg.get("whatsapp") or {}
    if wa.get("enabled"):
        _run("whatsapp", lambda: send_whatsapp(caption, image_path, wa.get("token"), wa.get("phone_id"), wa.get("to")))

    return results
