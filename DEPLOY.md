# Free Cloud Deployment Guide — AgroScout v2

AgroScout v2 uses **Flask + OpenCV + NumPy + Gemini** (no Streamlit needed) and includes ready-to-use config files for three free cloud hosts.

## Which Free Host Should You Pick?

| Host | Free Tier | Best For | Files Included |
|---|---|---|---|
| **Hugging Face Spaces (Docker)** ⭐ | Free 2 vCPU, **16 GB RAM**, HTTPS | **Best overall** — zero bundle-size limits, fast OpenCV, phone camera & ESP32-CAM work smoothly | `Dockerfile` |
| **Render.com (Web Service)** ⭐ | Free 512 MB RAM, auto-deploy from GitHub, HTTPS | **Easiest GitHub deploy** — sleeps after 15 min idle, wakes on next visit | `render.yaml` |
| **Vercel (Serverless)** | Free serverless functions, HTTPS | Lightweight demos only — see important caveats below | `vercel.json`, `api/index.py` |

---

## Option 1: Hugging Face Spaces (Recommended — Free 16 GB RAM, No Sleep Lag)

1. Create a free account at **huggingface.co** → click **New Space**.
2. Name it `agroscout`, choose **SDK: Docker** → **Blank** → **Free CPU basic (2 vCPU, 16 GB RAM)**.
3. Upload all files from this folder (or push via Git).
4. *(Optional)* In Space **Settings → Variables and secrets**, add `GEMINI_API_KEY`, `NTFY_TOPIC`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, etc.
5. Wait ~2 minutes for the Docker build. Your live HTTPS URL (`https://<user>-agroscout.hf.space`) is ready—open it on your phone to use the rear camera or upload photos!

---

## Option 2: Render.com (Recommended — Free Auto-Deploy from GitHub)

1. Push this folder to a free **GitHub** repository.
2. Go to **dashboard.render.com** → **New +** → **Blueprint** (or **Web Service**).
3. Connect your GitHub repo. Render automatically reads `render.yaml`:
   - **Build Command**: `pip install -r requirements.txt`
   - **Start Command**: `gunicorn app:app --bind 0.0.0.0:$PORT --workers 1 --threads 4 --timeout 120`
   - **Health Check**: `/ping`
4. Click **Deploy**. In ~2 minutes you get a free `https://agroscout-app.onrender.com` URL.
5. *(Optional)* Add your API keys under **Environment** in Render, or just enter them in the browser UI.

---

## Option 3: Vercel (Important Serverless Caveats)

`vercel.json` and `api/index.py` are included, and `analysis.py` automatically switches storage to `/tmp/agroscout_data` when `VERCEL=1` is detected.

**Before deploying on Vercel, note two Vercel platform limits for Python CV apps:**
1. **250 MB unzipped function size limit**: `opencv-python-headless` + `numpy` + `google-genai` can approach or exceed Vercel's free serverless size limit depending on wheel versions. If Vercel rejects the bundle size during build, use **Render.com** or **Hugging Face Spaces** instead (both are 100% free and have no serverless lambda size limit).
2. **Ephemeral `/tmp` storage**: Serverless functions spin down and don't share disk across instances, so multi-frame scan sessions and ESP32-CAM streaming are much more reliable on **Render** or **Hugging Face Spaces**.

To deploy on Vercel anyway:
1. Push to GitHub → import the repo at **vercel.com/new**.
2. Keep defaults (`vercel.json` handles routing to `api/index.py`) and click **Deploy**.
