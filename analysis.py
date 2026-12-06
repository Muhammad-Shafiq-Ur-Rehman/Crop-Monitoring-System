"""Local & cloud-compatible image analysis engine for AgroScout.

For every frame it automatically:
  1. Detects PLANTS / GRASS (green pixels via Excess-Green index) -> crop health via VARI (0-100).
  2. Detects SOIL, preferring a ring around the plants -> optical moisture index (0-100).
  3. Produces a 3-panel composite heatmap: Original | Plant health | Soil moisture.

ingest(img_bgr, ...) is the single entry point used by:
  - app.py (web image uploads, browser/phone camera captures, ESP32-CAM pushes)
  - capture.py (local laptop webcam / camera URL / video file)
"""
import json
import os
import threading
import time
from pathlib import Path

import cv2
import numpy as np


def _resolve_data_dir() -> Path:
    custom = os.getenv("AGROSCOUT_DATA_DIR", "").strip()
    if custom:
        return Path(custom)
    # Vercel & similar serverless platforms have a read-only filesystem except /tmp
    if os.getenv("VERCEL") or os.getenv("AWS_LAMBDA_FUNCTION_NAME"):
        return Path("/tmp/agroscout_data")
    return Path(__file__).resolve().parent / "data"


DATA = _resolve_data_dir()
CFG_PATH = DATA / "config.json"
DEFAULT_CFG = {
    "L_dry": 170.0,    # soil lightness (LAB L, 0-255) when bone dry (calibrated in UI)
    "L_wet": 100.0,    # soil lightness when freshly watered         (calibrated in UI)
    "exg_thr": 0.08,   # plant/soil threshold on Excess Green
    "dry_thr": 0.35,   # moisture index below this -> DRY
    "ok_thr": 0.60,    # moisture index above this -> WET/OK
    "blur_min": 40.0,  # frames with Laplacian variance below this are dropped
}
_lock = threading.Lock()


def load_cfg() -> dict:
    DATA.mkdir(parents=True, exist_ok=True)
    cfg = dict(DEFAULT_CFG)
    if CFG_PATH.exists():
        try:
            cfg.update(json.loads(CFG_PATH.read_text(encoding="utf-8")))
        except Exception:
            pass
    return cfg


def save_cfg(cfg: dict) -> dict:
    DATA.mkdir(parents=True, exist_ok=True)
    merged = dict(DEFAULT_CFG)
    merged.update(cfg)
    CFG_PATH.write_text(json.dumps(merged, indent=2), encoding="utf-8")
    return merged


def current_session_name() -> str:
    DATA.mkdir(parents=True, exist_ok=True)
    f = DATA / "session.txt"
    if not f.exists() or not f.read_text(encoding="utf-8").strip():
        name = time.strftime("scan_%Y%m%d_%H%M%S")
        f.write_text(name, encoding="utf-8")
        return name
    return f.read_text(encoding="utf-8").strip()


def new_session() -> str:
    DATA.mkdir(parents=True, exist_ok=True)
    name = time.strftime("scan_%Y%m%d_%H%M%S")
    (DATA / "session.txt").write_text(name, encoding="utf-8")
    d = session_dir()
    rep_file = d / "latest_report.json"
    if rep_file.exists():
        rep_file.unlink()
    return name


def session_dir() -> Path:
    d = DATA / current_session_name()
    for sub in ("frames", "maps", "reports"):
        (d / sub).mkdir(parents=True, exist_ok=True)
    return d


def ryg(score: np.ndarray) -> np.ndarray:
    """score 0..1 -> BGR colour: 0 = red (bad/dry), 0.5 = yellow, 1 = green (good/wet)."""
    s = np.clip(score, 0, 1)
    out = np.zeros(s.shape + (3,), np.uint8)
    out[..., 1] = 255 * np.minimum(1, 2 * s)
    out[..., 2] = 255 * np.minimum(1, 2 * (1 - s))
    return out


def _overlay(img: np.ndarray, mask: np.ndarray, score: np.ndarray) -> np.ndarray:
    blend = (0.35 * img + 0.65 * ryg(score)).astype(np.uint8)
    out = img.copy()
    out[mask] = blend[mask]
    return out


def _label(img: np.ndarray, text: str) -> np.ndarray:
    cv2.rectangle(img, (0, 0), (img.shape[1], 28), (15, 23, 42), -1)
    cv2.putText(img, text, (10, 20), cv2.FONT_HERSHEY_SIMPLEX, 0.58, (248, 250, 252), 1, cv2.LINE_AA)
    return img


def analyze(img_bgr: np.ndarray, cfg: dict):
    """Returns (metrics dict, 3-panel composite BGR image)."""
    img = cv2.resize(img_bgr, (640, 480), interpolation=cv2.INTER_AREA)
    f = img.astype(np.float32) + 1e-6
    B, G, R = f[..., 0], f[..., 1], f[..., 2]
    tot = R + G + B
    exg = 2 * G / tot - R / tot - B / tot

    # --- plants / grass -------------------------------------------------
    veg = (exg > cfg["exg_thr"]).astype(np.uint8)
    veg = cv2.morphologyEx(veg, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8)).astype(bool)

    vari = np.clip((G - R) / (G + R - B + 1e-3), -1, 1)
    health_map = np.clip((vari + 0.05) / 0.35, 0, 1)          # 0..1
    veg_pct = float(veg.mean() * 100)
    if veg.sum() > 300:
        health = float(health_map[veg].mean() * 100)
        vari_mean = float(vari[veg].mean())
        plant_status = "HEALTHY" if health >= 65 else "STRESSED" if health >= 40 else "POOR"
    else:
        health, vari_mean, plant_status = None, None, "NO PLANT"

    # --- soil (ignore deep shadow and glare) ---------------------------
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    valid = (hsv[..., 2] > 50) & (hsv[..., 2] < 245)
    soil = (~veg) & valid
    L = cv2.cvtColor(img, cv2.COLOR_BGR2LAB)[..., 0].astype(np.float32)

    ring = cv2.dilate(veg.astype(np.uint8), cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (61, 61))).astype(bool) & soil
    if ring.sum() > 1500:
        sel, soil_src = ring, "near_plant"
    elif soil.sum() > 1500:
        sel, soil_src = soil, "all_soil"
    else:
        sel, soil_src = None, "none"

    span = max(cfg["L_dry"] - cfg["L_wet"], 1.0)
    if sel is not None:
        soil_L = float(L[sel].mean())
        moisture = float(np.clip((cfg["L_dry"] - soil_L) / span, 0, 1) * 100)
        soil_status = ("DRY - needs water" if moisture < cfg["dry_thr"] * 100
                       else "MODERATE" if moisture < cfg["ok_thr"] * 100 else "WET / OK")
    else:
        soil_L, moisture, soil_status = None, None, "NO SOIL VISIBLE"

    # --- composite image: original | plant health | soil moisture ------
    m_map = np.clip((cfg["L_dry"] - cv2.GaussianBlur(L, (21, 21), 0)) / span, 0, 1)
    p1 = _label(img.copy(), "Original")
    p2 = _label(_overlay(img, veg, health_map), "Plant health (green=good)")
    p3 = _label(_overlay(img, soil, m_map), "Soil moisture (red=dry)")
    comp = np.hstack([cv2.resize(p, (480, 360)) for p in (p1, p2, p3)])

    metrics = {
        "health": None if health is None else round(health, 1),
        "vari": None if vari_mean is None else round(vari_mean, 3),
        "veg_pct": round(veg_pct, 1),
        "plant_status": plant_status,
        "soil_L": None if soil_L is None else round(soil_L, 1),
        "moisture": None if moisture is None else round(moisture, 1),
        "soil_status": soil_status,
        "soil_src": soil_src,
    }
    return metrics, comp


def ingest(img_bgr: np.ndarray, bypass_blur: bool = False, source: str = "camera", filename: str = ""):
    """Blur-check, analyse and save one frame. Returns (row or None, info dict)."""
    t0 = time.perf_counter()
    DATA.mkdir(parents=True, exist_ok=True)
    (DATA / "last_seen.txt").write_text(str(time.time()), encoding="utf-8")
    cfg = load_cfg()
    small = cv2.resize(img_bgr, (640, 480), interpolation=cv2.INTER_AREA)
    sharp = float(cv2.Laplacian(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY), cv2.CV_32F).var())
    if not bypass_blur and sharp < cfg["blur_min"]:
        return None, {"skipped": "blurry", "sharp": round(sharp)}

    metrics, comp = analyze(small, cfg)
    with _lock:
        cv2.imwrite(str(DATA / "latest_camera.jpg"), img_bgr, [cv2.IMWRITE_JPEG_QUALITY, 85])
        d = session_dir()
        res = d / "results.jsonl"
        existing = [json.loads(x) for x in res.read_text(encoding="utf-8").splitlines() if x.strip()] if res.exists() else []
        idx = (max(r["idx"] for r in existing) + 1) if existing else 1
        cv2.imwrite(str(d / "frames" / f"{idx:04d}.jpg"), img_bgr, [cv2.IMWRITE_JPEG_QUALITY, 90])
        cv2.imwrite(str(d / "maps" / f"{idx:04d}.jpg"), comp, [cv2.IMWRITE_JPEG_QUALITY, 85])
        row = {
            "idx": idx,
            "t": time.strftime("%H:%M:%S"),
            "source": source,
            "filename": filename,
            "sharp": round(sharp),
            **metrics,
            "ms": round((time.perf_counter() - t0) * 1000),
        }
        with open(res, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(row) + "\n")
    return row, {}


def reanalyze_session() -> list:
    """Re-run analysis on every saved frame in the current session with the current config."""
    cfg = load_cfg()
    with _lock:
        d = session_dir()
        res = d / "results.jsonl"
        if not res.exists():
            return []
        old_rows = [json.loads(x) for x in res.read_text(encoding="utf-8").splitlines() if x.strip()]
        new_rows = []
        for r in old_rows:
            fp = d / "frames" / f"{r['idx']:04d}.jpg"
            if not fp.exists():
                continue
            img = cv2.imread(str(fp))
            if img is None:
                continue
            t0 = time.perf_counter()
            metrics, comp = analyze(img, cfg)
            cv2.imwrite(str(d / "maps" / f"{r['idx']:04d}.jpg"), comp, [cv2.IMWRITE_JPEG_QUALITY, 85])
            updated = dict(r)
            updated.update(metrics)
            updated["ms"] = round((time.perf_counter() - t0) * 1000)
            new_rows.append(updated)
        res.write_text("\n".join(json.dumps(x) for x in new_rows) + ("\n" if new_rows else ""), encoding="utf-8")
        return new_rows


def delete_point(idx: int) -> bool:
    """Delete a capture point and its saved AI report from the current session."""
    with _lock:
        d = session_dir()
        res = d / "results.jsonl"
        if not res.exists():
            return False
        rows = [json.loads(x) for x in res.read_text(encoding="utf-8").splitlines() if x.strip()]
        kept = [r for r in rows if r.get("idx") != idx]
        if len(kept) == len(rows):
            return False
        res.write_text("\n".join(json.dumps(x) for x in kept) + ("\n" if kept else ""), encoding="utf-8")
        for sub, ext in (("frames", "jpg"), ("maps", "jpg"), ("reports", "json")):
            p = d / sub / f"{idx:04d}.{ext}"
            if p.exists():
                p.unlink()
        return True
