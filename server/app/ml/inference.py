import asyncio
import io
import json
import math
import threading
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.config import settings
from app.errors import ModelUnavailableError

_model_load_lock = threading.Lock()
BACKEND_DIR = Path(__file__).resolve().parents[2]

PLANT_NAME_OVERRIDES = {
    "Pepper,_bell": "Bell Pepper",
    "Corn_(maize)": "Corn",
    "Cherry_(including_sour)": "Cherry",
}

DISEASE_NAME_OVERRIDES = {
    "Apple_scab": "Apple Scab",
    "Black_rot": "Black Rot",
    "Cedar_apple_rust": "Cedar Apple Rust",
    "Powdery_mildew": "Powdery Mildew",
    "Cercospora_leaf_spot Gray_leaf_spot": "Gray Leaf Spot",
    "Common_rust_": "Common Rust",
    "Northern_Leaf_Blight": "Northern Leaf Blight",
    "Esca_(Black_Measles)": "Esca (Black Measles)",
    "Leaf_blight_(Isariopsis_Leaf_Spot)": "Leaf Blight",
    "Haunglongbing_(Citrus_greening)": "Huanglongbing (Citrus Greening)",
    "Bacterial_spot": "Bacterial Spot",
    "Early_blight": "Early Blight",
    "Late_blight": "Late Blight",
    "Leaf_scorch": "Leaf Scorch",
    "Leaf_Mold": "Leaf Mold",
    "Septoria_leaf_spot": "Septoria Leaf Spot",
    "Spider_mites Two-spotted_spider_mite": "Spider Mites",
    "Target_Spot": "Target Spot",
    "Tomato_Yellow_Leaf_Curl_Virus": "Yellow Leaf Curl Virus",
    "Tomato_mosaic_virus": "Mosaic Virus",
    "healthy": "Healthy",
}


@dataclass
class CustomModelBundle:
    model: Any
    arch: str
    classes: list[str]
    eval_transform: Any
    confidence_threshold: float
    centroids: Any
    cos_sim_threshold: float
    energy_threshold: float | None
    max_entropy_ratio: float


def _resolve_backend_path(raw_path: str) -> Path:
    path = Path(raw_path).expanduser()
    if not path.is_absolute():
        path = BACKEND_DIR / path
    return path.resolve()


def _build_custom_architecture(arch: str, num_classes: int, dropout: float):
    import torch.nn as nn
    from torchvision import models

    if arch == "efficientnet_b0":
        model = models.efficientnet_b0(weights=None)
        in_features = model.classifier[1].in_features
        model.classifier = nn.Sequential(
            nn.Dropout(p=dropout, inplace=True),
            nn.Linear(in_features, num_classes),
        )
        return model

    if arch == "mobilenet_v3_large":
        model = models.mobilenet_v3_large(weights=None)
        in_features = model.classifier[3].in_features
        model.classifier[2] = nn.Dropout(p=dropout, inplace=True)
        model.classifier[3] = nn.Linear(in_features, num_classes)
        return model

    raise ValueError(f"Unsupported custom model architecture: {arch}")


@lru_cache(maxsize=1)
def _load_custom_model_cached(model_path_str: str, metadata_path_str: str) -> CustomModelBundle:
    if not model_path_str.strip():
        raise ModelUnavailableError() from ValueError("CUSTOM_MODEL_PATH is not configured")

    ckpt_path = _resolve_backend_path(model_path_str)
    if not ckpt_path.is_file():
        raise ModelUnavailableError() from FileNotFoundError(
            f"Custom model checkpoint not found: {ckpt_path}"
        )

    meta_path = _resolve_backend_path(metadata_path_str) if metadata_path_str.strip() else None

    try:
        import torch
        from torchvision import transforms

        device = torch.device("cpu")
        ckpt = torch.load(ckpt_path, map_location=device, weights_only=False)
        arch = ckpt["arch"]
        classes: list[str] = list(ckpt["classes"])
        num_classes = int(ckpt.get("num_classes", len(classes)))
        dropout = float(ckpt.get("config", {}).get("dropout", 0.25))

        model = _build_custom_architecture(arch=arch, num_classes=num_classes, dropout=dropout)
        model.load_state_dict(ckpt["model_state_dict"])
        model.to(device)
        model.eval()

        metadata: dict[str, Any] = {}
        if meta_path and meta_path.is_file():
            with open(meta_path, "r", encoding="utf-8") as f:
                metadata = json.load(f)

        preproc = metadata.get("preprocessing") or ckpt.get("preprocessing") or {}
        image_size = int(preproc.get("image_size", 224))
        mean = list(preproc.get("mean", [0.485, 0.456, 0.406]))
        std = list(preproc.get("std", [0.229, 0.224, 0.225]))

        eval_transform = transforms.Compose([
            transforms.Resize((image_size, image_size)),
            transforms.ToTensor(),
            transforms.Normalize(mean=mean, std=std),
        ])

        ood_cal = metadata.get("ood_calibration", {})
        centroids_list = ood_cal.get("centroids")
        centroids = (
            torch.tensor(centroids_list, dtype=torch.float32, device=device)
            if centroids_list is not None
            else None
        )
        cos_sim_threshold = float(ood_cal.get("cos_sim_threshold", 0.50))
        energy_threshold = (
            float(ood_cal["energy_threshold"]) if "energy_threshold" in ood_cal else None
        )
        default_thresh = float(metadata.get("confidence_threshold", settings.CONFIDENCE_THRESHOLD))

        return CustomModelBundle(
            model=model,
            arch=arch,
            classes=classes,
            eval_transform=eval_transform,
            confidence_threshold=default_thresh,
            centroids=centroids,
            cos_sim_threshold=cos_sim_threshold,
            energy_threshold=energy_threshold,
            max_entropy_ratio=0.55,
        )
    except ModelUnavailableError:
        raise
    except Exception as exc:
        raise ModelUnavailableError() from exc


def load_custom_model() -> CustomModelBundle:
    """Load and cache the custom-trained PyTorch model once."""
    with _model_load_lock:
        return _load_custom_model_cached(
            settings.CUSTOM_MODEL_PATH,
            settings.CUSTOM_MODEL_METADATA_PATH,
        )


def _run_custom_inference_sync(image_bytes: bytes) -> dict[str, Any]:
    import torch
    import torch.nn.functional as F
    from PIL import Image, ImageOps

    bundle = load_custom_model()

    with Image.open(io.BytesIO(image_bytes)) as img:
        rgb = ImageOps.exif_transpose(img).convert("RGB")

    tensor = bundle.eval_transform(rgb).unsqueeze(0)

    with torch.inference_mode():
        feats = bundle.model.features(tensor)
        pooled = bundle.model.avgpool(feats)
        emb = torch.flatten(pooled, 1)
        logits = bundle.model.classifier(emb)
        probs = F.softmax(logits, dim=1)[0]

        energy = float((-torch.logsumexp(logits, dim=1))[0].item())
        entropy = float((-(probs * torch.log(probs.clamp(min=1e-12))).sum()).item())
        entropy_ratio = entropy / math.log(max(2, len(bundle.classes)))

        max_cos_sim: float | None = None
        if bundle.centroids is not None:
            emb_norm = F.normalize(emb, p=2, dim=1)
            cos_sims = torch.matmul(emb_norm, bundle.centroids.T)
            max_cos_sim = float(cos_sims.max(dim=1).values[0].item())

    top_k = min(5, len(bundle.classes))
    top_probs, top_indices = torch.topk(probs, k=top_k)
    predictions = [
        {
            "label": bundle.classes[int(idx)],
            "score": round(float(prob), 5),
        }
        for prob, idx in zip(top_probs.tolist(), top_indices.tolist())
    ]

    best_conf = float(predictions[0]["score"])
    threshold = max(settings.CONFIDENCE_THRESHOLD, bundle.confidence_threshold)

    rejection_reasons: list[str] = []
    if best_conf < threshold:
        rejection_reasons.append(f"low_confidence ({best_conf:.3f} < {threshold:.3f})")
    if max_cos_sim is not None and max_cos_sim < bundle.cos_sim_threshold:
        rejection_reasons.append(f"ood_feature_distance ({max_cos_sim:.3f} < {bundle.cos_sim_threshold:.3f})")
    if bundle.energy_threshold is not None and energy > bundle.energy_threshold:
        rejection_reasons.append(f"high_energy_ood ({energy:.3f} > {bundle.energy_threshold:.3f})")
    if entropy_ratio > bundle.max_entropy_ratio:
        rejection_reasons.append(f"high_entropy ({entropy_ratio:.3f} > {bundle.max_entropy_ratio:.3f})")

    return {
        "predictions": predictions,
        "is_inconclusive": len(rejection_reasons) > 0,
        "rejection_reasons": rejection_reasons,
    }


async def run_custom_inference(image_bytes: bytes) -> dict[str, Any]:
    """Run image classification with the custom-trained PyTorch model."""
    return await asyncio.to_thread(_run_custom_inference_sync, image_bytes)


def _format_class_label(label: str) -> tuple[str, str, bool]:
    if "___" in label:
        raw_plant, raw_disease = label.split("___", 1)
    else:
        raw_plant, raw_disease = "Unknown", label

    plant = PLANT_NAME_OVERRIDES.get(raw_plant, raw_plant.replace("_", " ").strip())
    disease = DISEASE_NAME_OVERRIDES.get(raw_disease, raw_disease.replace("_", " ").strip())
    is_healthy = "healthy" in raw_disease.lower()
    return plant, disease, is_healthy


def parse_prediction(inference_output: dict[str, Any] | list) -> dict[str, Any]:
    """Parse custom model output into normalized diagnosis fields."""
    if isinstance(inference_output, list):
        predictions = inference_output
        is_inconclusive = False
        rejection_reasons = []
    else:
        predictions = inference_output.get("predictions", [])
        is_inconclusive = bool(inference_output.get("is_inconclusive", False))
        rejection_reasons = list(inference_output.get("rejection_reasons", []))

    if not predictions:
        raise ValueError("The model returned no predictions.")

    top = predictions[0]
    label = str(top.get("label", ""))
    confidence = float(top.get("score", 0.0))
    plant, disease, is_healthy = _format_class_label(label)
    low_confidence = is_inconclusive or (confidence < settings.CONFIDENCE_THRESHOLD)

    return {
        "label": label,
        "plant": plant,
        "disease": disease,
        "confidence": round(confidence, 4),
        "is_healthy": is_healthy,
        "is_low_confidence": low_confidence,
        "rejection_reasons": rejection_reasons,
        "raw_predictions": predictions[:5],
    }
