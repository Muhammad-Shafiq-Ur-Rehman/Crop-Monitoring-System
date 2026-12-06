"""Gemini diagnosis, rule-based offline fallback, and per-point report persistence.

Environment variables (all optional; can also be entered in the web dashboard):
  GEMINI_API_KEY   from Google AI Studio
  GEMINI_MODEL     default gemini-2.5-flash
"""
import json
import os
import time

import cv2
import requests

from analysis import session_dir
from notifications import combine_caption, send_whatsapp, wa_configured

MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")

PROMPT = """You are a cautious agronomy assistant for small farmers in Pakistan.
You get field/plant photo(s) plus measurements computed by software.
Return ONLY JSON with exactly this shape:
{
 "crop_guess": "string or 'unknown'",
 "overall_status": "HEALTHY | WATCH | ACTION NEEDED",
 "issues": [{"point": <capture point number>, "problem": "string", "confidence": 0.0-1.0,
             "likely_cause": "string", "action": "string"}],
 "irrigation": {"needed": true/false, "advice": "string"},
 "fertilizer_note": "string",
 "message_en": "Alert message, max 450 characters, plain text",
 "message_ur": "same message in simple Urdu, max 450 characters"
}
Rules: base conclusions ONLY on the provided photo(s); give GENERAL advice (type of fertilizer / irrigation timing),
never exact chemical doses; if the image looks healthy say so; lower the confidence when unsure;
end both messages with a reminder to confirm with a local agronomist."""


# ------------------------------------------------------------------ helpers
def results_rows() -> list:
    f = session_dir() / "results.jsonl"
    if not f.exists():
        return []
    return [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines() if x.strip()]


def save_latest_report(rep: dict) -> None:
    f = session_dir() / "latest_report.json"
    f.write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")


def load_latest_report() -> dict | None:
    f = session_dir() / "latest_report.json"
    if not f.exists():
        return None
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except Exception:
        return None


def save_point_report(idx: int, rep: dict) -> None:
    """Save an isolated AI report for a single capture point."""
    rdir = session_dir() / "reports"
    rdir.mkdir(parents=True, exist_ok=True)
    f = rdir / f"{idx:04d}.json"
    f.write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")


def load_point_report(idx: int) -> dict | None:
    f = session_dir() / "reports" / f"{idx:04d}.json"
    if not f.exists():
        return None
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except Exception:
        return None


def load_all_point_reports() -> dict:
    """Return {str(idx): report_dict} for every point that has a saved report."""
    rdir = session_dir() / "reports"
    if not rdir.exists():
        return {}
    out = {}
    for p in sorted(rdir.glob("*.json")):
        try:
            idx = int(p.stem)
            out[str(idx)] = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
    return out


def _small_jpeg(path, max_side=768) -> bytes:
    img = cv2.imread(str(path))
    h, w = img.shape[:2]
    s = max_side / max(h, w)
    if s < 1:
        img = cv2.resize(img, (int(w * s), int(h * s)), interpolation=cv2.INTER_AREA)
    _, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 80])
    return buf.tobytes()


def pick_single_frame(rows: list, idx: int) -> tuple[list, dict]:
    """Pick ONLY the specified capture point so different plants are never mixed."""
    target = next((r for r in rows if r["idx"] == idx), None)
    if target is None:
        raise ValueError(f"Capture point #{idx} not found.")
    fp = session_dir() / "frames" / f"{target['idx']:04d}.jpg"
    if not fp.exists():
        raise ValueError(f"Image file for point #{idx} is missing.")
    return [(_small_jpeg(fp), target)], target


def pick_frames(rows: list) -> list:
    """Up to 3 frames across a whole session: driest soil, least healthy plants, latest."""
    d = session_dir()
    cands = []
    wet = [r for r in rows if r.get("moisture") is not None]
    if wet:
        cands.append(min(wet, key=lambda r: r["moisture"]))
    hh = [r for r in rows if r.get("health") is not None]
    if hh:
        cands.append(min(hh, key=lambda r: r["health"]))
    cands.append(rows[-1])
    seen, out = set(), []
    for r in cands:
        if r["idx"] not in seen:
            fp = d / "frames" / f"{r['idx']:04d}.jpg"
            if fp.exists():
                seen.add(r["idx"])
                out.append((_small_jpeg(fp), r))
    return out


def best_map(rows: list):
    """Heatmap image to send: the driest capture point (or the latest)."""
    ms = [r for r in rows if r.get("moisture") is not None]
    target = min(ms, key=lambda r: r["moisture"]) if ms else rows[-1]
    return session_dir() / "maps" / f"{target['idx']:04d}.jpg"


def whatsapp_caption(rep: dict) -> str:
    return combine_caption(rep.get("message_en", ""), rep.get("message_ur", ""), limit=1000)


# Backward-compatible alias used by capture.py
wa_send = send_whatsapp


# ------------------------------------------------------------------- Gemini
def available_gemini_models(api_key: str) -> list:
    """Return Gemini models that advertise generateContent for this API key."""
    r = requests.get(
        "https://generativelanguage.googleapis.com/v1beta/models",
        params={"key": api_key},
        timeout=15,
    )
    r.raise_for_status()
    models = []
    for item in r.json().get("models", []):
        methods = item.get("supportedGenerationMethods", [])
        name = item.get("name", "").removeprefix("models/")
        if name and "generateContent" in methods:
            models.append(name)
    return sorted(models)


def gemini_report(frames: list, api_key: str | None = None, model: str | None = None) -> dict:
    """frames: list of (jpeg_bytes, metrics_dict)."""
    from google import genai
    from google.genai import types

    key = (api_key or os.getenv("GEMINI_API_KEY", "")).strip()
    if not key:
        raise ValueError("Missing Gemini API key.")
    model_name = (model or MODEL).strip()
    client = genai.Client(api_key=key, http_options=types.HttpOptions(timeout=25000))
    parts = [PROMPT]
    for jpg, m in frames:
        keep = {k: m.get(k) for k in ("idx", "health", "plant_status", "veg_pct", "moisture", "soil_status")}
        parts.append(f"Capture point {m['idx']} measurements: {json.dumps(keep)}")
        parts.append(types.Part.from_bytes(data=jpg, mime_type="image/jpeg"))

    def call(cfg):
        return client.models.generate_content(model=model_name, contents=parts, config=cfg)

    base = dict(response_mime_type="application/json")
    try:
        resp = call(types.GenerateContentConfig(thinking_config=types.ThinkingConfig(thinking_budget=0), **base))
    except Exception as e:
        if "thinking" not in str(e).lower():
            raise
        resp = call(types.GenerateContentConfig(**base))
    rep = json.loads(resp.text)
    rep["source"] = f"Gemini ({model_name})"
    return rep


def local_report(rows: list) -> dict:
    """Rule-based fallback: works with no internet or API key."""
    h = [r["health"] for r in rows if r.get("health") is not None]
    avg_h = sum(h) / len(h) if h else 0
    dry = [r["idx"] for r in rows if str(r.get("soil_status", "")).startswith("DRY")]
    poor = [r["idx"] for r in rows if r.get("plant_status") in ("POOR", "STRESSED")]
    n = len(rows)
    status = "ACTION NEEDED" if (dry or avg_h < 40) else "WATCH" if poor else "HEALTHY"
    label = f"Point #{rows[0]['idx']}" if n == 1 else f"{n} capture points"
    en = (
        f"Field scan ({label}): Crop health {avg_h:.0f}/100. "
        + (f"Soil looks DRY at {len(dry)} point(s) - irrigate soon. " if dry else "Soil moisture looks adequate. ")
        + (f"{len(poor)} point(s) show stressed plants - inspect leaves. " if poor else "")
        + "Indicative only; confirm with an agronomist."
    )
    ur = (
        f"کھیت کا اسکین ({label}): فصل کی صحت {avg_h:.0f}/100۔ "
        + (f"{len(dry)} مقامات پر مٹی خشک ہے، جلد آبپاشی کریں۔ " if dry else "مٹی میں نمی مناسب ہے۔ ")
        + (f"{len(poor)} مقامات پر پودے کمزور ہیں، پتوں کا معائنہ کریں۔ " if poor else "")
        + "یہ ابتدائی اندازہ ہے، ماہرِ زراعت سے تصدیق کریں۔"
    )
    return {
        "crop_guess": "unknown",
        "overall_status": status,
        "issues": [
            {
                "point": i,
                "problem": "Dry soil",
                "confidence": 0.6,
                "likely_cause": "Low soil moisture (optical index)",
                "action": "Irrigate",
            }
            for i in dry
        ],
        "irrigation": {"needed": bool(dry), "advice": "Irrigate dry zones" if dry else "No irrigation needed now"},
        "fertilizer_note": "Not assessed in offline mode.",
        "message_en": en,
        "message_ur": ur,
        "source": "Local rules (offline)",
    }


def run_report(use_gemini=None, send=None):
    """Whole report step for CLI scripts: Gemini (or offline rules) then WhatsApp."""
    rows = results_rows()
    if not rows:
        raise RuntimeError("no analysed frames in the current scan")
    use_gemini = bool(os.getenv("GEMINI_API_KEY")) if use_gemini is None else use_gemini
    send = wa_configured() if send is None else send

    t0 = time.perf_counter()
    try:
        rep = gemini_report(pick_frames(rows)) if use_gemini else local_report(rows)
    except Exception as e:
        print(f"Gemini failed ({e}); using offline rules")
        rep = local_report(rows)
    save_latest_report(rep)
    t1 = time.perf_counter()
    if send:
        wa_send(whatsapp_caption(rep), str(best_map(rows)))
    t2 = time.perf_counter()
    return rep, {"ai_s": t1 - t0, "whatsapp_s": t2 - t1, "sent": bool(send)}
