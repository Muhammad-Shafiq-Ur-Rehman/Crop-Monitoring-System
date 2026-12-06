"""Find which webcam index works and save a test photo.   python check_camera.py"""
import platform

import cv2

found = False
for idx in range(4):
    cap = cv2.VideoCapture(idx, cv2.CAP_DSHOW) if platform.system() == "Windows" else cv2.VideoCapture(idx)
    ok = cap.isOpened()
    frame = None
    if ok:
        for _ in range(10):                      # let auto-exposure settle
            ok, frame = cap.read()
    cap.release()
    if ok and frame is not None:
        name = f"camera_test_{idx}.jpg"
        cv2.imwrite(name, frame)
        print(f"Camera {idx}: OK, {frame.shape[1]}x{frame.shape[0]} - saved {name}  ->  use  --source {idx}")
        found = True
    else:
        print(f"Camera {idx}: not available")
if not found:
    print("No webcam found. Close Zoom/Teams/browser tabs using the camera and allow camera access for your terminal.")
