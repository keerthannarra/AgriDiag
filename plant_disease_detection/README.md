# Custom Plant Leaf Disease Detection AI

End-to-end PyTorch transfer learning pipeline for plant leaf disease classification using **EfficientNet-B0** (primary) and **MobileNetV3-Large** (comparison), with dataset auditing, stratified validation, OOD/uncertainty rejection, Grad-CAM explainability, ONNX export, and a FastAPI inference backend.

## Project Structure

```text
plant_disease_detection/
├── dataset/                 # Optional local dataset folder (auto-detects ../Plant_Disease Detection)
├── models/                  # Saved checkpoints (.pth), ONNX exports (.onnx), metadata (.json)
├── outputs/                 # Dataset reports, training curves, confusion matrices, Grad-CAMs
├── notebooks/               # Optional exploration notebooks
├── src/
│   ├── dataset.py           # Dataset inspection, duplicate/corruption checks, transforms, DataLoaders
│   ├── model.py             # EfficientNet-B0 & MobileNetV3-Large builders, freeze/unfreeze helpers
│   ├── train.py             # 2-phase transfer learning training loop with early stopping
│   ├── evaluate.py          # Untouched test-set evaluation, OOD calibration, model comparison
│   ├── predict.py           # Reusable inference, OOD/unknown rejection, ONNX export & parity check
│   ├── explainability.py    # Grad-CAM heatmap & overlay visualizations
│   └── utils.py             # Paths, seeding, device detection, JSON helpers
├── api/
│   └── main.py              # FastAPI backend (GET /health, POST /predict)
├── tests/
│   └── test_pipeline.py     # Unit and API integration tests
├── requirements.txt
└── README.md
```

## Setup

```powershell
uv venv .venv --python 3.12
uv pip install --python .venv\Scripts\python.exe -r requirements.txt
```

## 1. Dataset Inspection & Audit

```powershell
.\.venv\Scripts\python.exe -m src.dataset
```

Generates:
- `outputs/dataset_summary.json` and `outputs/dataset_summary.md`
- `outputs/class_distribution.png`
- `outputs/sample_images.png`

## 2. Model Training

Two-phase transfer learning (Phase 1: frozen backbone, train classifier head; Phase 2: unfreeze top backbone blocks and fine-tune with AdamW + CosineAnnealingLR + early stopping):

```powershell
# Full dataset training (recommended on GPU, 15-25 epochs)
.\.venv\Scripts\python.exe -m src.train --arch efficientnet_b0 --head-epochs 5 --finetune-epochs 15

# Comparison model
.\.venv\Scripts\python.exe -m src.train --arch mobilenet_v3_large --head-epochs 5 --finetune-epochs 15
```

For fast CPU runs, pass `--max-train-samples` (stratified across all classes), e.g. `--max-train-samples 3800 --head-epochs 3 --finetune-epochs 5 --unfreeze-blocks 2`.

## 3. Evaluation & Model Comparison

```powershell
.\.venv\Scripts\python.exe -m src.evaluate --arch efficientnet_b0
.\.venv\Scripts\python.exe -m src.evaluate --arch mobilenet_v3_large --compare
```

Generates per-model classification reports, confusion matrices, sample correct/incorrect predictions, top confused class pairs, and `outputs/model_comparison.md`.

## 4. Prediction & ONNX Export

```powershell
.\.venv\Scripts\python.exe -m src.predict --arch efficientnet_b0 --image path\to\leaf.jpg
.\.venv\Scripts\python.exe -m src.predict --arch efficientnet_b0 --export-onnx
```

## 5. FastAPI Backend

```powershell
.\.venv\Scripts\uvicorn.exe api.main:app --host 0.0.0.0 --port 8000
```

Endpoints:
- `GET /health`
- `POST /predict` (multipart form `file`, optional query `confidence_threshold`)

## 6. Run Tests

```powershell
.\.venv\Scripts\pytest.exe -v
```
