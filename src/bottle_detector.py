# src/bottle_detector.py
import time
import numpy as np
from picamera2 import Picamera2
from picamera2.devices import IMX500
from picamera2.devices.imx500 import NetworkIntrinsics

class IMX500BottleDetector:
    def __init__(self, model_path, confidence_threshold=0.5):
        self.model_path = model_path
        self.threshold = confidence_threshold
        self.picam2 = None
        self.imx500 = None
        self.is_running = False

        print(f"🔧 Initializing IMX500 with model: {model_path}")

        self.imx500 = IMX500(model_path)
        self.intrinsics = self.imx500.network_intrinsics or NetworkIntrinsics()
        self.intrinsics.task = "object detection"

        self.picam2 = Picamera2(self.imx500.camera_num)
        fps = self.intrinsics.inference_rate or 30
        self.config = self.picam2.create_preview_configuration(
            controls={"FrameRate": fps},
            buffer_count=12,
        )
        print("✅ Camera initialized.")

    def start(self, warmup_timeout=30):
        if self.is_running:
            print("⚠️ Camera is already running.")
            return

        print("🚀 Starting camera...")
        self.picam2.start(self.config, show_preview=False)
        time.sleep(1)

        # Flush a real frame through the pipeline before enabling auto aspect ratio
        # (mirrors what the working script does with capture_file)
        self.picam2.capture_metadata()
        self.imx500.set_auto_aspect_ratio()

        # Wait until the IMX500 actually starts producing inference outputs
        print(f"⏳ Waiting for first inference output (up to {warmup_timeout}s)...")
        deadline = time.time() + warmup_timeout
        while time.time() < deadline:
            metadata = self.picam2.capture_metadata()
            outputs = self.imx500.get_outputs(metadata, add_batch=True)
            if outputs is not None:
                print("✅ Camera ready — inference is live.")
                self.is_running = True
                return
            time.sleep(0.1)

        raise RuntimeError(
            f"IMX500 produced no inference output after {warmup_timeout}s. "
            "Check that the model path is correct and the camera is connected."
        )

    def stop(self):
        if not self.is_running:
            return
        print("🛑 Stopping camera...")
        self.picam2.stop()
        self.is_running = False
        print("✅ Camera stopped.")

    def get_detection(self, max_retries=10):
        """
        Runs inference and returns the highest-confidence detection above threshold.
        Retries up to max_retries times if the IMX500 returns no output.
        """
        if not self.is_running:
            print("⚠️ Camera is not running. Call start() first.")
            return None

        result = {
            'detected': False,
            'confidence': 0.0,
            'x': 0, 'y': 0, 'w': 0, 'h': 0
        }

        for attempt in range(max_retries):
            metadata = self.picam2.capture_metadata()
            outputs = self.imx500.get_outputs(metadata, add_batch=True)

            if outputs is None:
                time.sleep(0.05)
                continue

            boxes  = outputs[0][0]
            scores = outputs[1][0]

            for i in range(len(scores)):
                confidence = float(scores[i])

                if confidence > self.threshold:
                    x, y, w, h = boxes[i]

                    if x > 0 and y > 0:
                        result = {
                            'detected': True,
                            'confidence': confidence,
                            'x': int(x), 'y': int(y),
                            'w': int(w), 'h': int(h)
                        }
                        return result

            # Got valid outputs but nothing above threshold — that's a real result
            return result

        print(f"⚠️ get_detection: no inference output after {max_retries} attempts.")
        return result
    


# if __name__ == "__main__":
#     import sys

#     MODEL_PATH = "./models/network.rpk"
#     THRESHOLD  = 0.5

#     detector = IMX500BottleDetector(MODEL_PATH, confidence_threshold=THRESHOLD)

#     try:
#         detector.start()

#         print("\n🔍 Running 10 detection frames...\n")
#         for i in range(10):
#             result = detector.get_detection()

#             if result is None:
#                 print(f"[{i+1:02d}] ⚠️  No result returned.")
#             elif result['detected']:
#                 print(
#                     f"[{i+1:02d}] 🍾 DETECTED  "
#                     f"conf={result['confidence']*100:.1f}%  "
#                     f"x={result['x']} y={result['y']} "
#                     f"w={result['w']} h={result['h']}"
#                 )
#             else:
#                 print(f"[{i+1:02d}] ✗  Nothing above {THRESHOLD:.0%} threshold.")

#             time.sleep(0.2)

#     except RuntimeError as e:
#         print(f"\n❌ {e}")
#         sys.exit(1)

#     except KeyboardInterrupt:
#         print("\n⚠️  Interrupted.")

#     finally:
#         detector.stop()