#!/usr/bin/env python3
from picamera2 import Picamera2
from pathlib import Path
from datetime import datetime
import time

def main():
    script_dir = Path(__file__).resolve().parent
    output_dir = script_dir / "photos"
    output_dir.mkdir(exist_ok=True)

    filename = output_dir / f"photo_{datetime.now().strftime('%Y%m%d_%H%M%S')}.jpg"

    picam2 = Picamera2()

    config = picam2.create_still_configuration(
        main={"size": (1080, 1920)}
    )
    picam2.configure(config)

    print("Starting camera...")
    picam2.start()
    time.sleep(2)

    print(f"Capturing: {filename}")
    picam2.capture_file(str(filename))

    print("Done.")
    print(f"Saved to: {filename}")

    picam2.stop()

if __name__ == "__main__":
    main()