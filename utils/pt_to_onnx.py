from ultralytics import YOLO

model = YOLO(r"C:\Users\magok\Desktop\rvm_model\runs\detect\runs\snapcyclev2_plastic_bottles\weights\best.pt")
model.export(format="onnx", imgsz=640, int8=False)