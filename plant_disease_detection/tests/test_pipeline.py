"""Integration and unit tests for the Plant Leaf Disease Detection pipeline."""

from __future__ import annotations

import io
from pathlib import Path

from fastapi.testclient import TestClient
import numpy as np
from PIL import Image
import pytest
import torch

from api.main import app
from src.dataset import get_transforms
from src.model import build_model, count_parameters, freeze_backbone, unfreeze_top_backbone_layers
from src.predict import UNCERTAIN_MESSAGE, PlantDiseasePredictor
from src.utils import IMAGE_SIZE, MODELS_DIR


def test_transforms_shape_and_rgb():
    train_tf, eval_tf = get_transforms(IMAGE_SIZE)
    img = Image.new("L", (300, 250), color=128)
    rgb = img.convert("RGB")
    t_train = train_tf(rgb)
    t_eval = eval_tf(rgb)
    assert t_train.shape == (3, IMAGE_SIZE, IMAGE_SIZE)
    assert t_eval.shape == (3, IMAGE_SIZE, IMAGE_SIZE)


def test_model_freeze_and_unfreeze():
    model = build_model("efficientnet_b0", num_classes=38, pretrained=False)
    freeze_backbone(model)
    frozen_counts = count_parameters(model)
    assert frozen_counts["trainable"] < frozen_counts["total"]

    unfreeze_top_backbone_layers(model, num_blocks=2)
    unfrozen_counts = count_parameters(model)
    assert unfrozen_counts["trainable"] > frozen_counts["trainable"]


@pytest.mark.skipif(
    not (MODELS_DIR / "efficientnet_b0_best.pth").exists(),
    reason="Trained EfficientNet-B0 checkpoint not yet available.",
)
def test_ood_rejection_on_non_leaf_images():
    predictor = PlantDiseasePredictor(arch="efficientnet_b0")
    # 1. Random noise image (non-leaf)
    rng = np.random.default_rng(123)
    noise = Image.fromarray(rng.integers(0, 256, size=(224, 224, 3), dtype=np.uint8))
    res_noise = predictor.predict(noise)
    assert res_noise["is_reliable"] is False
    assert res_noise["message"] == UNCERTAIN_MESSAGE

    # 2. Solid blue image (non-leaf)
    blue = Image.new("RGB", (224, 224), color=(20, 60, 220))
    res_blue = predictor.predict(blue)
    assert res_blue["is_reliable"] is False
    assert res_blue["message"] == UNCERTAIN_MESSAGE


@pytest.mark.skipif(
    not (MODELS_DIR / "efficientnet_b0_best.pth").exists(),
    reason="Trained EfficientNet-B0 checkpoint not yet available.",
)
def test_fastapi_predict_and_validation():
    client = TestClient(app)
    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["model_loaded"] is True

    # Invalid extension -> 400
    resp_bad_ext = client.post(
        "/predict",
        files={"file": ("notes.txt", b"not an image", "text/plain")},
    )
    assert resp_bad_ext.status_code == 400

    # Corrupted image bytes -> 400
    resp_corrupt = client.post(
        "/predict",
        files={"file": ("broken.jpg", b"not-a-real-jpeg", "image/jpeg")},
    )
    assert resp_corrupt.status_code == 400

    # Valid synthetic non-leaf image -> 200 with is_reliable=False
    buf = io.BytesIO()
    Image.new("RGB", (224, 224), color=(15, 35, 210)).save(buf, format="PNG")
    buf.seek(0)
    resp_valid = client.post(
        "/predict",
        files={"file": ("blue.png", buf.getvalue(), "image/png")},
    )
    assert resp_valid.status_code == 200
    body = resp_valid.json()
    assert len(body["top_predictions"]) == 3
    assert body["is_reliable"] is False
    assert body["message"] == UNCERTAIN_MESSAGE
