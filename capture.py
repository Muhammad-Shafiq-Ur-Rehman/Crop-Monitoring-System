"""Camera source -> analysis pipeline.  The source can be:

  0 (or 1, 2 ...)                  laptop / USB webcam
  http://192.168.x.x/capture       camera that serves a single JPEG per request (ESP32-CAM CameraWebServer)
  http://192.168.x.x:81/stream     MJPEG stream
  clip.mp4                         a video file (use --interval 0 to process every frame)

Examples:
  python capture.py --source 0
  python capture.py --source 0 --frames 8 --report      # scan 8 good frames, then AI report + WhatsApp
"""
import argparse
import platform
import sys
import time

import cv2
import numpy as np
import requests

from analysis import ingest


class Source:
    def __init__(self, src, width, height):
        self.src = src.strip()
        self.cap = None
        self.url = None
        self.is_cam = False
        self.is_file = False
        low = self.src.lower()
        if self.src.isdigit():
            self.is_cam = True
            idx = int(self.src)
            self.cap = cv2.VideoCapture(idx, cv2.CAP_DSHOW) if platform.system() == "Windows" else cv2.VideoCapture(idx)
            self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
            self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
        elif low.startswith(("http://", "https://")) and "/stream" not in low:
            self.url = self.src                                   # single-JPEG snapshot URL
        else:
            self.cap = cv2.VideoCapture(self.src)                 # video file, MJPEG/RTSP stream
            self.is_file = not low.startswith(("http", "rtsp"))

    def opened(self):
        return self.url is not None or (self.cap is not None and self.cap.isOpened())

    def read(self):
        if self.url:
            try:
                r = requests.get(self.url, timeout=5)
                r.raise_for_status()
                img = cv2.imdecode(np.frombuffer(r.content, np.uint8), cv2.IMREAD_COLOR)
                return img is not None, img
            except Exception as e:
                print(f"snapshot failed: {e}")
                return False, None
        return self.cap.read()

    def release(self):
        if self.cap is not None:
            self.cap.release()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--source", default="0", help="0 = laptop webcam, a camera URL, or a video file")
    ap.add_argument("--interval", type=float, default=1.5, help="seconds between analysed frames")
    ap.add_argument("--frames", type=int, default=0, help="stop after this many good frames (0 = run until Ctrl+C)")
    ap.add_argument("--width", type=int, default=1280)
    ap.add_argument("--height", type=int, default=720)
    ap.add_argument("--report", action="store_true", help="when finished, run the AI report and WhatsApp send")
    ap.add_argument("--preview", action="store_true", help="show a live preview window (press q to stop)")
    a = ap.parse_args()

    src = Source(a.source, a.width, a.height)
    if not src.opened():
        if a.source.strip().isdigit():
            print(f"ERROR: could not open webcam {a.source}. Close other apps using the camera, "
                  f"allow camera access for Python/terminal, or try --source 1.")
        else:
            print(f"ERROR: could not open source: {a.source}")
        return 1

    if src.is_cam:                                  # let auto-exposure / white balance settle
        for _ in range(10):
            src.read()
    print(f"Capturing from '{a.source}' every {a.interval}s ... Ctrl+C to stop")

    good, fails, last, failed = 0, 0, 0.0, False
    try:
        while True:
            ok, frame = src.read()
            if not ok or frame is None:
                if src.is_file:
                    break                           # end of video
                fails += 1
                if fails >= 10:
                    print("ERROR: camera stopped delivering frames")
                    failed = True
                    break
                time.sleep(0.5)
                continue
            fails = 0

            if a.preview:
                cv2.imshow("AgroScout camera (q = stop)", frame)
                if cv2.waitKey(1) & 0xFF == ord("q"):
                    break

            now = time.time()
            if now - last < a.interval:
                if src.url:
                    time.sleep(a.interval)
                continue                            # skip: keeps draining the webcam buffer
            last = now

            row, info = ingest(frame)
            if row is None:
                print(f"skipped blurry frame (sharpness {info['sharp']}); lower 'Blur filter' if this repeats")
                continue
            good += 1
            print(f"[{good}] health={row['health']}  moisture={row['moisture']}  "
                  f"plant={row['plant_status']}  soil={row['soil_status']}  ({row['ms']} ms)")
            if a.frames and good >= a.frames:
                break
    except KeyboardInterrupt:
        print("stopped")
    finally:
        src.release()
        if a.preview:
            cv2.destroyAllWindows()

    if failed and not good:
        return 1
    if a.report and good:
        from ai_report import run_report
        try:
            rep, t = run_report()
            print(f"\nReport source: {rep.get('source')}")
            print(rep["message_en"])
            print(rep["message_ur"])
            print(f"AI {t['ai_s']:.1f}s | WhatsApp {t['whatsapp_s']:.1f}s | sent={t['sent']}")
        except Exception as e:
            print(f"Report failed: {e}")
            return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
