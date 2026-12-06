"""Unified AgroScout Web App & API (replaces Streamlit + standalone server.py).

Run locally:
  python app.py

Run in production (Render / Hugging Face Spaces / Docker):
  gunicorn app:app --bind 0.0.0.0:$PORT --workers 1 --threads 4
"""
import csv
import io
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import cv2
import numpy as np
from flask import Flask, Response, jsonify, render_template, request, send_file

from ai_report import (
    available_gemini_models,
    best_map,
    gemini_report,
    load_all_point_reports,
    load_latest_report,
    load_point_report,
    local_report,
    pick_frames,
    pick_single_frame,
    results_rows,
    save_latest_report,
    save_point_report,
)
from analysis import (
    DATA,
    current_session_name,
    delete_point,
    ingest,
    load_cfg,
    new_session,
    reanalyze_session,
    save_cfg,
    session_dir,
)
from notifications import dispatch_notifications, format_scan_alert

HERE = Path(__file__).resolve().parent
IS_CLOUD = bool(
    os.getenv("VERCEL")
    or os.getenv("RENDER")
    or os.getenv("SPACE_ID")
    or os.getenv("RAILWAY_ENVIRONMENT")
    or os.getenv("KOYEB_APP_NAME")
)

app = Flask(
    __name__,
    template_folder=str(HERE / "templates"),
    static_folder=str(HERE / "static"),
)
app.config["MAX_CONTENT_LENGTH"] = 25 * 1024 * 1024  # 25 MB max upload

_cam_proc = None


def _env_channels_defaults() -> dict:
    return {
        "gemini": bool(os.getenv("GEMINI_API_KEY")),
        "telegram": bool(os.getenv("TELEGRAM_BOT_TOKEN") and os.getenv("TELEGRAM_CHAT_ID")),
        "ntfy": bool(os.getenv("NTFY_TOPIC")),
        "email": bool(os.getenv("SMTP_USER") and os.getenv("SMTP_PASS") and os.getenv("SMTP_TO")),
        "webhook": bool(os.getenv("WEBHOOK_URL")),
        "whatsapp": bool(os.getenv("WA_TOKEN") and os.getenv("WA_PHONE_ID") and os.getenv("WA_TO")),
    }


def _env_auto_channels() -> dict:
    return {
        "telegram": {"enabled": bool(os.getenv("TELEGRAM_BOT_TOKEN") and os.getenv("TELEGRAM_CHAT_ID"))},
        "ntfy": {"enabled": bool(os.getenv("NTFY_TOPIC"))},
        "email": {"enabled": bool(os.getenv("SMTP_USER") and os.getenv("SMTP_PASS") and os.getenv("SMTP_TO"))},
        "webhook": {"enabled": bool(os.getenv("WEBHOOK_URL"))},
        "whatsapp": {"enabled": bool(os.getenv("WA_TOKEN") and os.getenv("WA_PHONE_ID") and os.getenv("WA_TO"))},
    }


def _decode_image_bytes(raw: bytes):
    arr = np.frombuffer(raw, np.uint8)
    if arr.size == 0:
        return None
    return cv2.imdecode(arr, cv2.IMREAD_COLOR)


def _should_auto_notify(mode: str, row: dict) -> bool:
    if mode == "every":
        return True
    if mode == "alert":
        return str(row.get("soil_status", "")).startswith("DRY") or row.get("plant_status") == "POOR"
    return False


# ------------------------------------------------------------------ Pages & Health
@app.get("/")
def index():
    return render_template("index.html")


@app.get("/ping")
def ping():
    return "pong"


# ------------------------------------------------------------------ ESP32-CAM Push Endpoint
@app.post("/upload")
def esp32_upload():
    """Backward-compatible endpoint for farm_cam.ino (raw JPEG body)."""
    img = _decode_image_bytes(request.get_data())
    if img is None:
        return "bad image", 400
    row, info = ingest(img, bypass_blur=False, source="esp32")
    if row is None:
        print(f"skip blurry frame (sharpness {info['sharp']})")
        return "blurry-skipped", 200
    print(f"#{row['idx']}  health={row['health']}  moisture={row['moisture']}  {row['soil_status']}  ({row['ms']} ms)")

    auto_mode = os.getenv("AUTO_NOTIFY_ESP32", "").strip().lower()
    if _should_auto_notify(auto_mode, row):
        title, en, ur, prio = format_scan_alert(row)
        map_path = str(session_dir() / "maps" / f"{row['idx']:04d}.jpg")
        dispatch_notifications(_env_auto_channels(), title, en, ur, image_path=map_path, priority=prio, payload=row)

    return "ok"


# ------------------------------------------------------------------ Dashboard API
@app.get("/api/state")
def api_state():
    rows = results_rows()
    seen = DATA / "last_seen.txt"
    online = False
    if seen.exists():
        try:
            online = (time.time() - float(seen.read_text(encoding="utf-8").strip())) < 6
        except Exception:
            online = False

    hs = [r["health"] for r in rows if r.get("health") is not None]
    ms = [r for r in rows if r.get("moisture") is not None]
    dry = sum(1 for r in ms if str(r.get("soil_status", "")).startswith("DRY"))

    global _cam_proc
    cam_running = _cam_proc is not None and _cam_proc.poll() is None
    log_tail = ""
    logf = DATA / "capture.log"
    if logf.exists():
        log_tail = "\n".join(logf.read_text(encoding="utf-8", errors="ignore").splitlines()[-10:])

    return jsonify({
        "session": current_session_name(),
        "is_cloud": IS_CLOUD,
        "online": online,
        "cam_running": cam_running,
        "cam_log": log_tail,
        "config": load_cfg(),
        "env_configured": _env_channels_defaults(),
        "kpis": {
            "points": len(rows),
            "avg_health": round(sum(hs) / len(hs), 1) if hs else None,
            "dry_count": dry,
            "soil_count": len(ms),
            "latest_soil": rows[-1]["soil_status"] if rows else "-",
            "latest_ms": rows[-1]["ms"] if rows else None,
        },
        "rows": rows,
        "has_latest_raw": (DATA / "latest_camera.jpg").exists(),
        "report": load_latest_report(),
        "point_reports": load_all_point_reports(),
    })


@app.post("/api/upload")
def api_upload():
    """Accept 1 or many uploaded images (multipart/form-data) or a browser camera frame."""
    files = request.files.getlist("files")
    if not files and "file" in request.files:
        files = [request.files["file"]]
    if not files:
        return jsonify({"error": "No image files received."}), 400

    bypass_blur = request.form.get("bypass_blur", "true").lower() in ("1", "true", "yes", "on")
    source = request.form.get("source", "upload").strip() or "upload"
    auto_notify_mode = request.form.get("auto_notify_mode", "off").strip().lower()
    channels_raw = request.form.get("channels", "{}")
    try:
        channels_cfg = json.loads(channels_raw) if channels_raw else {}
    except Exception:
        channels_cfg = {}

    ingested = []
    skipped = []
    notify_results = {}

    for f in files:
        raw = f.read()
        img = _decode_image_bytes(raw)
        if img is None:
            skipped.append({"filename": f.filename, "reason": "unreadable image"})
            continue
        row, info = ingest(img, bypass_blur=bypass_blur, source=source, filename=f.filename or "")
        if row is None:
            skipped.append({"filename": f.filename, "reason": f"blurry (sharpness {info.get('sharp')})"})
        else:
            ingested.append(row)

    if ingested and auto_notify_mode in ("every", "alert"):
        trigger_row = next((r for r in reversed(ingested) if _should_auto_notify(auto_notify_mode, r)), None)
        if trigger_row is not None:
            title, en, ur, prio = format_scan_alert(trigger_row)
            map_path = str(session_dir() / "maps" / f"{trigger_row['idx']:04d}.jpg")
            notify_results = dispatch_notifications(
                channels_cfg, title, en, ur, image_path=map_path, priority=prio, payload=trigger_row
            )

    return jsonify({
        "ingested": ingested,
        "skipped": skipped,
        "notify_results": notify_results,
    })


@app.get("/api/image/latest")
def api_image_latest():
    p = DATA / "latest_camera.jpg"
    if not p.exists():
        return "not found", 404
    return send_file(p, mimetype="image/jpeg", max_age=0)


@app.get("/api/image/<kind>/<int:idx>")
def api_image_point(kind: str, idx: int):
    if kind not in ("frames", "maps"):
        return "invalid kind", 400
    p = session_dir() / kind / f"{idx:04d}.jpg"
    if not p.exists():
        return "not found", 404
    return send_file(p, mimetype="image/jpeg", max_age=0)


@app.post("/api/config")
def api_config():
    body = request.get_json(silent=True) or {}
    cfg = load_cfg()
    for key in ("L_dry", "L_wet", "exg_thr", "dry_thr", "ok_thr", "blur_min"):
        if key in body and body[key] is not None:
            cfg[key] = float(body[key])
    saved = save_cfg(cfg)
    return jsonify({"config": saved})


@app.post("/api/calibrate")
def api_calibrate():
    body = request.get_json(silent=True) or {}
    kind = body.get("kind")
    idx = body.get("idx")
    rows = results_rows()
    if not rows:
        return jsonify({"error": "No frames available to calibrate from."}), 400
    target = next((r for r in rows if r["idx"] == idx), rows[-1]) if idx else rows[-1]
    soil_L = target.get("soil_L")
    if soil_L is None:
        return jsonify({"error": f"Point #{target['idx']} has no visible soil to calibrate."}), 400
    cfg = load_cfg()
    if kind == "dry":
        cfg["L_dry"] = float(soil_L)
    elif kind == "wet":
        cfg["L_wet"] = float(soil_L)
    else:
        return jsonify({"error": "kind must be 'dry' or 'wet'"}), 400
    saved = save_cfg(cfg)
    updated_rows = reanalyze_session()
    return jsonify({"config": saved, "reanalyzed": len(updated_rows)})


@app.post("/api/reanalyze")
def api_reanalyze():
    updated = reanalyze_session()
    return jsonify({"reanalyzed": len(updated)})


@app.post("/api/session/new")
def api_session_new():
    name = new_session()
    return jsonify({"session": name})


@app.delete("/api/point/<int:idx>")
def api_delete_point(idx: int):
    ok = delete_point(idx)
    if not ok:
        return jsonify({"error": "Point not found"}), 404
    return jsonify({"deleted": idx})


@app.get("/api/export/csv")
def api_export_csv():
    rows = results_rows()
    buf = io.StringIO()
    cols = ["idx", "t", "source", "filename", "health", "vari", "veg_pct", "plant_status", "soil_L", "moisture", "soil_status", "sharp", "ms"]
    writer = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    return Response(
        buf.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": f"attachment; filename={current_session_name()}.csv"},
    )


@app.get("/api/export/json")
def api_export_json():
    payload = {
        "session": current_session_name(),
        "config": load_cfg(),
        "rows": results_rows(),
        "session_report": load_latest_report(),
        "point_reports": load_all_point_reports(),
    }
    return Response(
        json.dumps(payload, ensure_ascii=False, indent=2),
        mimetype="application/json",
        headers={"Content-Disposition": f"attachment; filename={current_session_name()}.json"},
    )


# ------------------------------------------------------------------ AI Report (Isolated Per-Point by Default)
@app.post("/api/ai/models")
def api_ai_models():
    body = request.get_json(silent=True) or {}
    key = (body.get("api_key") or os.getenv("GEMINI_API_KEY", "")).strip()
    if not key:
        return jsonify({"error": "Enter a Gemini API key first."}), 400
    try:
        models = available_gemini_models(key)
        return jsonify({"models": models})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.post("/api/ai/report")
def api_ai_report():
    body = request.get_json(silent=True) or {}
    rows = results_rows()
    if not rows:
        return jsonify({"error": "No analysed frames in the current scan yet."}), 400

    scope = (body.get("scope") or "point").strip().lower()
    idx = body.get("idx")
    use_gemini = bool(body.get("use_gemini", True))
    api_key = (body.get("api_key") or os.getenv("GEMINI_API_KEY", "")).strip()
    model = (body.get("model") or os.getenv("GEMINI_MODEL", "gemini-2.5-flash")).strip()
    auto_notify = bool(body.get("auto_notify", False))
    channels_cfg = body.get("channels") or {}

    t0 = time.perf_counter()
    warning = None

    if scope == "point":
        target_idx = int(idx) if idx is not None else rows[-1]["idx"]
        try:
            frames, target_row = pick_single_frame(rows, target_idx)
        except ValueError as e:
            return jsonify({"error": str(e)}), 404

        if use_gemini and api_key:
            try:
                rep = gemini_report(frames, api_key=api_key, model=model)
            except Exception as e:
                warning = f"Gemini failed ({e}); fell back to offline rule-based report."
                rep = local_report([target_row])
        else:
            rep = local_report([target_row])

        rep["scope"] = "point"
        rep["point_idx"] = target_idx
        rep["filename"] = target_row.get("filename", "")
        rep["elapsed_s"] = round(time.perf_counter() - t0, 2)
        save_point_report(target_idx, rep)
        map_path = str(session_dir() / "maps" / f"{target_idx:04d}.jpg")
        title = f"AgroScout Point #{target_idx}: {rep.get('overall_status', 'SCAN')}"
    else:
        if use_gemini and api_key:
            try:
                rep = gemini_report(pick_frames(rows), api_key=api_key, model=model)
            except Exception as e:
                warning = f"Gemini failed ({e}); fell back to offline rule-based report."
                rep = local_report(rows)
        else:
            rep = local_report(rows)

        rep["scope"] = "session"
        rep["elapsed_s"] = round(time.perf_counter() - t0, 2)
        save_latest_report(rep)
        map_path = str(best_map(rows))
        title = f"AgroScout Session Report: {rep.get('overall_status', 'SCAN')}"

    notify_results = {}
    if auto_notify and channels_cfg:
        prio = "high" if rep.get("overall_status") == "ACTION NEEDED" else "default"
        notify_results = dispatch_notifications(
            channels_cfg,
            title=title,
            text_en=rep.get("message_en", ""),
            text_ur=rep.get("message_ur", ""),
            image_path=map_path,
            priority=prio,
            payload=rep,
        )

    return jsonify({"report": rep, "warning": warning, "notify_results": notify_results})


# ------------------------------------------------------------------ Instant Notifications
@app.post("/api/notify/send")
def api_notify_send():
    body = request.get_json(silent=True) or {}
    channels_cfg = body.get("channels") or {}
    scope = (body.get("scope") or "point").strip().lower()
    idx = body.get("idx")
    rows = results_rows()

    if not rows:
        return jsonify({"error": "Nothing to send yet — upload or scan at least one image first."}), 400

    target_idx = int(idx) if idx is not None else rows[-1]["idx"]
    target_row = next((r for r in rows if r["idx"] == target_idx), rows[-1])

    rep = load_point_report(target_row["idx"]) if scope == "point" else load_latest_report()
    if rep:
        title = f"AgroScout {'Point #' + str(target_row['idx']) if scope == 'point' else 'Session'}: {rep.get('overall_status', 'SCAN')}"
        text_en = rep.get("message_en", "")
        text_ur = rep.get("message_ur", "")
        prio = "high" if rep.get("overall_status") == "ACTION NEEDED" else "default"
        img_path = str(session_dir() / "maps" / f"{target_row['idx']:04d}.jpg") if scope == "point" else str(best_map(rows))
        payload = rep
    else:
        title, text_en, text_ur, prio = format_scan_alert(target_row)
        img_path = str(session_dir() / "maps" / f"{target_row['idx']:04d}.jpg")
        payload = target_row

    results = dispatch_notifications(channels_cfg, title, text_en, text_ur, image_path=img_path, priority=prio, payload=payload)
    if not results:
        return jsonify({"error": "No notification channel is enabled. Enable at least one channel first."}), 400
    return jsonify({"results": results})


@app.post("/api/notify/test")
def api_notify_test():
    body = request.get_json(silent=True) or {}
    channels_cfg = body.get("channels") or {}
    results = dispatch_notifications(
        channels_cfg,
        title="AgroScout Test Alert",
        text_en="Connection verified! AgroScout instant notifications are active.",
        text_ur="رابطہ کامیاب! ایگرو اسکاؤٹ کے فوری پیغامات فعال ہیں۔",
        image_path=None,
        priority="default",
    )
    if not results:
        return jsonify({"error": "Enable at least one notification channel to test."}), 400
    return jsonify({"results": results})


# ------------------------------------------------------------------ Local Webcam Subprocess
@app.post("/api/camera/start")
def api_camera_start():
    global _cam_proc
    if IS_CLOUD:
        return jsonify({"error": "Local webcam capture is disabled on cloud hosts. Use 'Phone / Web Cam' or 'Upload Photos' instead."}), 400
    if _cam_proc is not None and _cam_proc.poll() is None:
        return jsonify({"status": "already running"})
    body = request.get_json(silent=True) or {}
    src = str(body.get("source", "0")).strip() or "0"
    interval = str(body.get("interval", 1.5))
    DATA.mkdir(parents=True, exist_ok=True)
    log = open(DATA / "capture.log", "w", encoding="utf-8")
    _cam_proc = subprocess.Popen(
        [sys.executable, "-u", str(HERE / "capture.py"), "--source", src, "--interval", interval],
        stdout=log,
        stderr=subprocess.STDOUT,
        cwd=str(HERE),
    )
    return jsonify({"status": "started"})


@app.post("/api/camera/stop")
def api_camera_stop():
    global _cam_proc
    if _cam_proc is not None and _cam_proc.poll() is None:
        _cam_proc.terminate()
    _cam_proc = None
    return jsonify({"status": "stopped"})


if __name__ == "__main__":
    port = int(os.getenv("PORT", 5000))
    print(f"\n  AgroScout Dashboard running at:  http://localhost:{port}")
    print(f"  ESP32-CAM upload endpoint:       http://<your-ip>:{port}/upload\n")
    app.run(host="0.0.0.0", port=port, threaded=True)
