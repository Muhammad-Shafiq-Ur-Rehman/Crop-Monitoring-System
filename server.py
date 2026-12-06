"""Backward-compatible launcher.

AgroScout v2 unifies the web dashboard and ESP32-CAM /upload endpoint in app.py.
Running `python server.py` simply starts the unified server on port 5000.
"""
import os
from app import app

if __name__ == "__main__":
    port = int(os.getenv("PORT", 5000))
    print(f"\n  AgroScout Dashboard + ESP32 Receiver running at: http://localhost:{port}\n")
    app.run(host="0.0.0.0", port=port, threaded=True)
