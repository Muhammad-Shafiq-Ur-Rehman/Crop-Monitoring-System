## Deployment URL

https://crop-monitoring-system-blond.vercel.app/

https://crop-monitoring-system-4w09.onrender.com/



https://github.com/user-attachments/assets/4b927589-7831-441e-b391-d79b09e712a9


# AgroScout v2 — Crop Health & Soil Moisture Studio

AgroScout v2 replaces the old Streamlit dashboard + separate `server.py` with a **single unified Flask + HTML/CSS/JS web studio** that is easy to customize visually, supports **photo uploads**, **phone/browser live camera**, **instant multi-channel notifications**, and **free cloud deployment**.

## What Changed from v1

| Feature | v1 (Old) | v2 (Upgraded) |
|---|---|---|
| **Web UI Framework** | Streamlit (rigid layout, rerun flicker) | **Flask + HTML5 / CSS3 / Vanilla JS + Chart.js** (full visual control, Light/Dark mode, click-to-zoom lightbox, point-by-point inspector) |
| **Image Input** | Local webcam / ESP32-CAM only | **Drag & drop single/batch photo upload** + **Phone/Browser Camera (`getUserMedia`)** + Local webcam + ESP32-CAM `POST /upload` |
| **Instant Notifications** | WhatsApp Cloud API only (expiring tokens) | **ntfy.sh (zero-account mobile push)** + **Telegram Bot** + **Email (SMTP)** + **Discord / Webhook** + **Browser Push & Sound** + **WhatsApp** + **Auto-Notify on Scan / DRY Alert** |
| **Editing & Tuning** | Sliders only applied to future frames | **Set DRY / Set WET + Re-analyze All Frames** button + delete individual points + CSV/JSON export |
| **Cloud Deployment** | Local laptop only | Ready for **Render.com (Free)**, **Hugging Face Spaces (Free 16 GB Docker)**, and **Vercel** (`render.yaml`, `Dockerfile`, `vercel.json`) |

## Quick Start (Local)

```bash
pip install -r requirements.txt
python app.py
```

Open **http://localhost:5000** in your browser.

- **Upload Photos tab**: Drag & drop 1 or multiple plant/soil images for instant ~40 ms analysis.
- **Phone / Web Cam tab**: Scan directly from your browser camera (works on phones over HTTPS when deployed).
- **Local Stream tab**: Runs `capture.py` on your local webcam (`0`), snapshot URL, or `.mp4` clip.
- **ESP32-CAM tab**: `farm_cam.ino` continues to POST directly to `http://<your-ip>:5000/upload` (no firmware rewrite needed!).

> Note: `requirements.txt` uses `opencv-python-headless` so cloud Linux builds succeed cleanly. The browser UI already provides live preview; if you specifically want `capture.py --preview` desktop OpenCV windows locally, install `opencv-python` instead.

## Instant Notification Setup (Free Alternatives to WhatsApp)

All channels can be configured right in the **Instant Notifications** card (stored in your browser's `localStorage`) or via server environment variables (see `.env.example`).

1. **ntfy.sh (Fastest — 15 seconds, no account needed)**
   - Install the free **ntfy** app on Android or iOS (or open `https://ntfy.sh`).
   - Subscribe to any unique topic name, e.g. `agroscout-myfarm-2026`.
   - Enable **ntfy.sh Push** in AgroScout, enter that topic name, and click **Send Test Alert**.
   - Set **Auto-Notify** to *On DRY / POOR Alert* or *Every Scan* for instant mobile pushes with heatmaps.

2. **Telegram Bot (Free forever, no expiring tokens)**
   - Message `@BotFather` on Telegram → `/newbot` → copy the **Bot Token**.
   - Open your new bot and tap **Start** (or send "hi").
   - Message `@userinfobot` to get your numeric **Chat ID**.
   - Enable **Telegram Bot** in AgroScout and paste both values. Sends the heatmap photo + English & Urdu caption instantly.

3. **Email (SMTP)**
   - For Gmail: turn on 2-Step Verification, create a 16-character **App Password**, and use `smtp.gmail.com` port `587`. Sends a styled HTML email (with RTL Urdu) + attached heatmap JPG.

4. **Discord / Slack / Zapier / Make Webhook**
   - Paste any Discord channel webhook URL (sends a rich embed + heatmap image) or generic JSON webhook URL.

5. **Browser Alerts**
   - Click **🔔 Browser Alerts** in the top bar for instant desktop/mobile browser popups + audio chime.

## Easy Visual Customization

Because Streamlit is gone, you have 100% control over the UI with zero build step:
- **Colors, fonts & spacing**: Edit the `:root` variables at the top of `static/styles.css`.
- **Layout & cards**: Edit `templates/index.html`.
- **Interactions & charts**: Edit `static/app.js`.

## Free Cloud Deployment

See **[DEPLOY.md](DEPLOY.md)** for step-by-step instructions to deploy for free on **Render.com** (recommended), **Hugging Face Spaces** (free 16 GB RAM Docker), or **Vercel**.
