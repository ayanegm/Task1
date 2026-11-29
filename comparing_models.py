!pip install -q torchmetrics pycocotools
from pathlib import Path
import time
from PIL import Image
import torch
import torch.nn as nn
from torch.optim import Adam
from torchmetrics.detection.mean_ap import MeanAveragePrecision
from torchvision.models.detection import (
    fasterrcnn_resnet50_fpn_v2,
    maskrcnn_resnet50_fpn,
    ssd300_vgg16,
)
from torchvision.transforms import functional as F

device = "cuda" if torch.cuda.is_available() else "cpu"
print("Using device:", device)

# YOLO 0..79 class index -> standard COCO category_id mapping
YOLO_TO_COCO_ID = [
    1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 13, 14, 15, 16, 17, 18, 19, 20, 21,
    22, 23, 24, 25, 27, 28, 31, 32, 33, 34, 35, 36, 37, 38, 39, 40, 41, 42, 43, 44,
    46, 47, 48, 49, 50, 51, 52, 53, 54, 55, 56, 57, 58, 59, 60, 61, 62, 63, 64, 65,
    67, 70, 72, 73, 74, 75, 76, 77, 78, 79, 80, 81, 82, 84, 85, 86, 87, 88, 89, 90,
]

base_dir = Path("coco128")
img_dir = base_dir / "images" / "train2017"
lbl_dir = base_dir / "labels" / "train2017"


def iter_coco128_items(img_dir: Path, lbl_dir: Path):
  """Yields (img_path, PIL.Image, list_of_(cls_idx, cx, cy, bw, bh)) once for reuse."""
  for img_path in sorted(img_dir.glob("*.*")):
    if img_path.suffix.lower() not in {".jpg", ".jpeg", ".png"}:
      continue
    img = Image.open(img_path).convert("RGB")
    lbl_path = lbl_dir / f"{img_path.stem}.txt"
    anns = []
    if lbl_path.exists():
      for line in lbl_path.read_text().strip().splitlines():
        if line.strip():
          cls_idx, cx, cy, bw, bh = map(float, line.split())
          anns.append((int(cls_idx), cx, cy, bw, bh))
    yield img_path, img, anns


def load_detection_samples(img_dir: Path, lbl_dir: Path):
  samples = []
  for _, img, anns in iter_coco128_items(img_dir, lbl_dir):
    w_img, h_img = img.size
    boxes, labels = [], []
    for cls_idx, cx, cy, bw, bh in anns:
      x1 = max(0.0, (cx - bw / 2) * w_img)
      y1 = max(0.0, (cy - bh / 2) * h_img)
      x2 = min(float(w_img), (cx + bw / 2) * w_img)
      y2 = min(float(h_img), (cy + bh / 2) * h_img)
      if x2 > x1 and y2 > y1:
        boxes.append([x1, y1, x2, y2])
        labels.append(YOLO_TO_COCO_ID[cls_idx])

    samples.append((
        F.to_tensor(img),
        {
            "boxes": (
                torch.tensor(boxes, dtype=torch.float32)
                if boxes
                else torch.zeros((0, 4))
            ),
            "labels": (
                torch.tensor(labels, dtype=torch.int64)
                if labels
                else torch.zeros((0,), dtype=torch.int64)
            ),
        },
    ))
  return samples

samples = load_detection_samples(img_dir, lbl_dir)
print(f"Loaded {len(samples)} detection images", flush=True)

models = {
    "Faster R-CNN": fasterrcnn_resnet50_fpn_v2(weights="DEFAULT").to(device).eval(),
    "Mask R-CNN": maskrcnn_resnet50_fpn(weights="DEFAULT").to(device).eval(),
    "SSD300": ssd300_vgg16(weights="DEFAULT").to(device).eval(),
}

results = []
with torch.no_grad():
  for name, model in models.items():
    start = time.time()
    metric = MeanAveragePrecision(iou_type="bbox")
    for img_tensor, target in samples:
      pred = model([img_tensor.to(device)])[0]
      metric.update(
          [{
              "boxes": pred["boxes"].cpu(),
              "scores": pred["scores"].cpu(),
              "labels": pred["labels"].cpu(),
          }],
          [{"boxes": target["boxes"], "labels": target["labels"]}],
      )
    scores = metric.compute()
    elapsed = time.time() - start
    print(f"Finished {name} in {elapsed:.1f}s", flush=True)
    results.append({
        "Model": name,
        "mAP50-95": round(scores["map"].item(), 4),
        "mAP50": round(scores["map_50"].item(), 4),
        "Time (s)": round(elapsed, 1),
    })

print(f"\n{'Model':<15} {'mAP50-95':<10} {'mAP50':<10} {'Time (s)':<10}")
print("-" * 47)
for r in results:
  print(
      f"{r['Model']:<15} {r['mAP50-95']:<10} {r['mAP50']:<10} {r['Time (s)']:<10}"
  )
IMG_SIZE = 64
SEQ_LEN = IMG_SIZE
INPUT_SIZE = 3 * IMG_SIZE

X_list, Y_list = [], []
classes_seen = {}

for _, img, anns in iter_coco128_items(img_dir, lbl_dir):
  if not anns:
    continue
  raw_cls = anns[0][0]
  if raw_cls not in classes_seen:
    classes_seen[raw_cls] = len(classes_seen)

  resized = img.resize((IMG_SIZE, IMG_SIZE))
  seq_img = F.to_tensor(resized).permute(1, 2, 0).reshape(SEQ_LEN, INPUT_SIZE)
  X_list.append(seq_img)
  Y_list.append(classes_seen[raw_cls])

X_rnn = torch.stack(X_list).to(device)
Y_rnn = torch.tensor(Y_list, dtype=torch.long).to(device)

#Loaded 128 detection images
#Finished Faster R-CNN in 21.9s
#Finished Mask R-CNN in 20.7s
#Finished SSD300 in 7.2s

#Model           mAP50-95   mAP50      Time (s)  
#-----------------------------------------------
#Faster R-CNN    0.5739     0.7817     21.9      
#Mask R-CNN      0.5109     0.754      20.7      
#SSD300          0.3286     0.5229     7.2 
class ImageRNNClassifier(nn.Module):

  def __init__(self, input_size, hidden_size, num_classes):
    super().__init__()
    self.rnn = nn.RNN(input_size, hidden_size, batch_first=True)
    self.fc = nn.Linear(hidden_size, num_classes)

  def forward(self, x):
    _, h_n = self.rnn(x)
    return self.fc(h_n[-1])


torch.manual_seed(0)
rnn_model = ImageRNNClassifier(
    INPUT_SIZE, hidden_size=128, num_classes=len(classes_seen)
).to(device)
criterion = nn.CrossEntropyLoss()
optimizer = Adam(rnn_model.parameters(), lr=1e-3)

for epoch in range(1, 31):
  rnn_model.train()
  optimizer.zero_grad()
  loss = criterion(rnn_model(X_rnn), Y_rnn)
  loss.backward()
  optimizer.step()

  if epoch % 10 == 0 or epoch == 1:
    rnn_model.eval()
    with torch.no_grad():
      acc = (rnn_model(X_rnn).argmax(dim=1) == Y_rnn).float().mean().item() * 100
    print(f"RNN Epoch {epoch:02d} | Loss: {loss.item():.4f} | Acc: {acc:.2f}%")

#RNN Epoch 01 | Loss: 3.8368 | Acc: 19.05%
#RNN Epoch 10 | Loss: 3.4022 | Acc: 19.05%
#RNN Epoch 20 | Loss: 3.2329 | Acc: 19.05%
#RNN Epoch 30 | Loss: 2.9734 | Acc: 23.81%
#YOLO

import time
from torchmetrics.detection.mean_ap import MeanAveragePrecision
from ultralytics import YOLO

yolo_model = YOLO("yolo26n.pt")  # downloads COCO weights automatically

start = time.time()
metric = MeanAveragePrecision(iou_type="bbox")

for img_tensor, target in samples:
  img_np = (
      (img_tensor.permute(1, 2, 0).numpy() * 255).clip(0, 255).astype("uint8")
  )
  res = yolo_model.predict(
      img_np, verbose=False, device=0 if device == "cuda" else "cpu"
  )[0]

  boxes = res.boxes.xyxy.cpu()
  scores_conf = res.boxes.conf.cpu()
  labels = torch.tensor(
      [YOLO_TO_COCO_ID[int(c)] for c in res.boxes.cls.cpu()], dtype=torch.int64
  )

  metric.update(
      [{"boxes": boxes, "scores": scores_conf, "labels": labels}],
      [{"boxes": target["boxes"], "labels": target["labels"]}],
  )

scores = metric.compute()
elapsed = time.time() - start

print(f"YOLO (yolo26n) finished in {elapsed:.1f}s")
print(f"mAP50-95: {scores['map'].item():.4f} | mAP50: {scores['map_50'].item():.4f}")
#YOLO (yolo26n) finished in 4.1s
#mAP50-95: 0.3938 | mAP50: 0.5023
######################################

#mAP50 (map_50): Uses a lenient overlap threshold of 50% IoU (0.50). A box that roughly covers the object still counts as a hit. Because the bar is lower, mAP50 scores are higher.

#mAP50-95 (map): Averages Average Precision across 10 strict IoU thresholds from 50% to 95% in steps of 5% (0.50, 0.55, ..., 0.95). To score high here, the model must draw tight, well-aligned bounding boxes, not just roughly locate the object. Because strict alignment is harder, mAP50-95 is lower than mAP50 for every detector.
#########################
#Fastest to Slowest (Inference Time on 128 images):

#YOLO (yolo26n) — 4.1s (Fastest)

#SSD300 — 7.2s

#Mask R-CNN — 20.7s

#Faster R-CNN — 21.9s (Slowest)

#Most Accurate to Least Accurate (mAP50-95):

#Faster R-CNN — 0.5739 (Highest accuracy)

#Mask R-CNN — 0.5109

#YOLO (yolo26n) — 0.3938

#SSD300 — 0.3286 (Lowest tight-box accuracy)
