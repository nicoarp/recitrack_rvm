#!/usr/bin/env python3
"""
IMX500 YOLOv8n inference test - Filtered Output
Loads the model, captures one frame, prints bottle detection status.
"""

import time
from pathlib import Path
import numpy as np
from picamera2 import Picamera2
from picamera2.devices import IMX500
from picamera2.devices.imx500 import NetworkIntrinsics

ROOT       = Path(__file__).parent.parent
MODEL_PATH = ROOT / "models" / "network.rpk"
MAX_WAIT   = 30

def main():
    # ── Load model onto IMX500 ────────────────────────────────────────────────
    print(f"Loading model: {MODEL_PATH}")
    imx500 = IMX500(str(MODEL_PATH))
    intrinsics = imx500.network_intrinsics or NetworkIntrinsics()
    intrinsics.task = "object detection"

    # ── Start camera ─────────────────────────────────────────────────────────
    picam2 = Picamera2(imx500.camera_num)
    fps = intrinsics.inference_rate or 30
    config = picam2.create_preview_configuration(
        controls={"FrameRate": fps},
        buffer_count=12,
    )
    picam2.start(config, show_preview=False)
    
    # Save a debug image to verify framing
    time.sleep(1)
    picam2.capture_file("ssh_debug.jpg")
    print("💾 Saved 'ssh_debug.jpg'.")
    
    imx500.set_auto_aspect_ratio()

    # ── Wait for inference output ─────────────────────────────────────────────
    print(f"Waiting for inference...")
    outputs  = None
    deadline = time.time() + MAX_WAIT
    while time.time() < deadline:
        metadata = picam2.capture_metadata()
        outputs  = imx500.get_outputs(metadata, add_batch=True)
        if outputs is not None:
            print("✅ Inference data received.")
            break
        time.sleep(0.1)

    if outputs is None:
        print(f"\n❌ No inference output after {MAX_WAIT}s.")
        picam2.stop()
        return

    # ── Process Results ───────────────────────────────────────────────────────

    boxes = outputs[0][0]
    scores = outputs[1][0]

    print(f"\nMax confidence in frame: {float(np.max(scores)):.3f}")

    THRESHOLD = 0.2
    found_anything = False

    for i in range(20):  # only show top few slots

        confidence = float(scores[i])

        if confidence > 0.05:

            x, y, w, h = boxes[i]

            print(
                f"[{i}] "
                f"conf={confidence:.3f} "
                f"x={x:.1f} y={y:.1f} "
                f"w={w:.1f} h={h:.1f}"
            )

        if confidence > THRESHOLD:

            x, y, w, h = boxes[i]

            if x > 0 and y > 0:

                print("\n🍾 BOTTLE DETECTED")
                print(f"Confidence: {confidence*100:.1f}%")

                found_anything = True

    if not found_anything:
        print("\nNo bottle detected.")

    picam2.stop()

if __name__ == "__main__":
    main()