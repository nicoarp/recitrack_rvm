# Python virtual environment: `rvm`

This README shows how to create a Python virtual environment called `rvm`, activate it, deactivate it, install packages from `requirements.txt`, and run Python scripts using that environment.[1][2]

## Create the environment

Run this inside your project folder:

```bash
python3 -m venv --system-site-packages rvm
```

This creates a local virtual environment in a folder named `rvm`.[1][3]

## Activate the environment

On Raspberry Pi OS or Linux:

```bash
source rvm/bin/activate
```

When it is active, your terminal usually shows `(rvm)` at the beginning of the prompt.[1][4]

## Deactivate the environment

When you are done working in the environment:

```bash
deactivate
```

This exits the virtual environment and returns you to the system Python.[1][4]

## Install packages from `requirements.txt`

After activating the environment, run:

```bash
pip install -r requirements.txt
```

This installs all packages listed in `requirements.txt` into the `rvm` environment.[1][2]

## Execute Python scripts

After activating the environment, run a script like this:

```bash
python script.py
```

Example:

```bash
python main.py
```

When the virtual environment is active, the `python` command uses the interpreter inside `rvm`, so the script runs with the packages installed in that environment.[5][6]

You can also run a script without activating the environment first by calling the Python executable directly:

```bash
./rvm/bin/python script.py
```

Example:

```bash
./rvm/bin/python main.py
```

This is useful for scripts, automation, or services because it runs the file with the correct virtual environment interpreter explicitly.[5][6]

## Typical workflow

```bash
cd my_project
python3 -m venv rvm
source rvm/bin/activate
pip install -r requirements.txt
python main.py
```

When finished:

```bash
deactivate
```

## Optional: save current packages to `requirements.txt`

If you install packages manually and want to save them:

```bash
pip freeze > requirements.txt
```

This writes the currently installed package versions into `requirements.txt`.[1][2]

# Raspberry Pi AI Camera test

This is a simple Python test for a Raspberry Pi AI Camera using `Picamera2`. The Raspberry Pi AI Camera uses the Sony IMX500 sensor and integrates with Raspberry Pi's `libcamera`, `rpicam-apps`, and `Picamera2` stack.

## Before running

Make sure:

- The camera is physically connected correctly to the CSI connector on the Raspberry Pi 5.
- Your Raspberry Pi OS is updated.
- The AI camera firmware package is installed:

```bash
sudo apt update && sudo apt full-upgrade
sudo apt install imx500-all
sudo reboot
```

The `imx500-all` package installs firmware files, prepackaged AI models, and IMX500 support for Raspberry Pi camera software.

## Quick hardware check

Before using Python, test that the camera is detected:

```bash
rpicam-hello --timeout 5000
```

`rpicam-hello` is Raspberry Pi's basic preview tool for supported cameras, including the AI Camera.

To list connected cameras:

```bash
rpicam-hello --list-cameras
```

## Python dependencies

At level system install
```bash
sudo apt install -y python3-libcamera
```

Install this on system before installing the package on env or install all python packages with requirements.txt on env

```bash
sudo apt install -y libcap-dev build-essential python3-dev
```

On Raspberry Pi OS, install Picamera2 with:

```bash
python -m pip install picamera2
```

The Raspberry Pi AI Camera documentation notes that many Picamera2 AI examples use OpenCV and `python3-munkres`.

## Run the test script

```bash
python3 ai_camera_test.py
```

The script:

- starts the camera,
- waits 2 seconds,
- captures one image,
- saves it in `~/ai_camera_test_output/ai_camera_test.jpg`.

## Script

```python
from picamera2 import Picamera2
import time
from pathlib import Path


def main():
    output_dir = Path.home() / "ai_camera_test_output"
    output_dir.mkdir(exist_ok=True)

    image_file = output_dir / "ai_camera_test.jpg"

    picam2 = Picamera2()
    config = picam2.create_preview_configuration(main={"size": (1280, 720)})
    picam2.configure(config)

    print("Starting camera preview...")
    picam2.start()
    time.sleep(2)

    print(f"Capturing image to: {image_file}")
    picam2.capture_file(str(image_file))

    print("Image captured successfully.")
    print(f"Saved file: {image_file}")

    picam2.stop()


if __name__ == "__main__":
    main()
```

## If it does not work

Try these checks:

- Confirm the ribbon cable orientation and seating.
- Reboot after installing `imx500-all`.
- Confirm the camera is visible with `rpicam-hello --list-cameras`.
- If using Raspberry Pi OS Lite over SSH, preview windows may require `--qt-preview` or no preview at all depending on your environment, because camera previews do not use X forwarding directly.

## Next steps

Once the basic capture works, you can test the built-in AI demos. Raspberry Pi provides IMX500 examples for object detection and pose estimation through both `rpicam-apps` and `Picamera2`.

To convert the packageOut.zip into .rpk format:

```bash
imx500-package -i packerOut.zip -o plastic_bottle.rpk
```