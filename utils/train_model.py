#!/usr/bin/env python3
from pathlib import Path
import os
import yaml
import torch

from roboflow import Roboflow
from ultralytics import YOLO


def main():
    workspace = "snapcyclev2"
    project_name = "plastic-bottles-ip5yb"
    version = 3

    print("PyTorch:", torch.__version__)
    print("CUDA:", torch.version.cuda)
    print("CUDA available:", torch.cuda.is_available())
    print("GPU count:", torch.cuda.device_count())
    print("Using GPU 0:", torch.cuda.get_device_name(0) if torch.cuda.is_available() else "CPU")

    api_key = "..."
    if not api_key:
        raise RuntimeError("Set ROBOFLOW_API_KEY in your environment before running.")

    rf = Roboflow(api_key=api_key)
    project = rf.workspace(workspace).project(project_name)
    dataset = project.version(version).download("yolov8")

    data_yaml = Path(dataset.location) / "data.yaml"

    with open(data_yaml, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f)

    data["path"] = str(Path(dataset.location).resolve())

    with open(data_yaml, "w", encoding="utf-8") as f:
        yaml.safe_dump(data, f, sort_keys=False)

    print("Dataset location:", dataset.location)
    print("data.yaml:", data_yaml)

    model = YOLO("yolov8n.pt")

    model.train(
        data=str(data_yaml),
        epochs=100,
        imgsz=640,
        batch=32,
        amp=True,
        workers=8,
        device=0 if torch.cuda.is_available() else "cpu",
        project="runs",
        name="snapcyclev2_plastic_bottles",
    )

    print("Training finished.")
    print("Best weights should be under:")
    print("runs/detect/snapcyclev2_plastic_bottles/weights/best.pt")


if __name__ == "__main__":
    main()