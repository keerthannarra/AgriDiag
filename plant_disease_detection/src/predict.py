"""Reusable inference, OOD/unknown-image rejection, and ONNX export/verification."""

from __future__ import annotations

import argparse
import io
import math
from pathlib import Path
from typing import Any

import numpy as np
import onnx
import onnxruntime as ort
from PIL import Image, ImageOps
import torch
import torch.nn.functional as F

from src.dataset import get_transforms
from src.evaluate import load_trained_model
from src.model import ArchName, extract_backbone_embedding
from src.utils import IMAGE_SIZE, MODELS_DIR, get_device, load_json

UNCERTAIN_MESSAGE = (
    "Unable to confidently identify the plant disease. "
    "Please upload a clearer leaf image or consult an agricultural expert."
)


class PlantDiseasePredictor:
    """End-to-end predictor with confidence gating and feature-space OOD rejection."""

    def __init__(
        self,
        arch: ArchName = "efficientnet_b0",
        checkpoint_path: str | Path | None = None,
        metadata_path: str | Path | None = None,
        confidence_threshold: float | None = None,
        device: torch.device | None = None,
    ):
        self.arch = arch
        self.device = device or get_device()
        self.ckpt_path = Path(checkpoint_path) if checkpoint_path else MODELS_DIR / f"{arch}_best.pth"
        self.meta_path = Path(metadata_path) if metadata_path else MODELS_DIR / f"{arch}_metadata.json"

        self.model, self.ckpt = load_trained_model(self.ckpt_path, self.device)
        self.classes: list[str] = self.ckpt["classes"]
        self.num_classes = len(self.classes)

        self.metadata = load_json(self.meta_path) if self.meta_path.exists() else {}
        default_thresh = float(self.metadata.get("confidence_threshold", 0.70))
        self.confidence_threshold = float(confidence_threshold if confidence_threshold is not None else default_thresh)

        ood_cal = self.metadata.get("ood_calibration", {})
        centroids_list = ood_cal.get("centroids")
        self.centroids: torch.Tensor | None = (
            torch.tensor(centroids_list, dtype=torch.float32, device=self.device)
            if centroids_list is not None
            else None
        )
        self.cos_sim_threshold: float = float(ood_cal.get("cos_sim_threshold", 0.50))
        self.energy_threshold: float | None = (
            float(ood_cal["energy_threshold"]) if "energy_threshold" in ood_cal else None
        )
        self.max_entropy_ratio: float = 0.55

        img_size = int(self.ckpt.get("preprocessing", {}).get("image_size", IMAGE_SIZE))
        _, self.eval_transform = get_transforms(image_size=img_size)

    def _load_rgb_image(self, image_input: str | Path | bytes | Image.Image) -> Image.Image:
        if isinstance(image_input, Image.Image):
            return ImageOps.exif_transpose(image_input).convert("RGB")
        if isinstance(image_input, (bytes, bytearray)):
            with Image.open(io.BytesIO(image_input)) as img:
                return ImageOps.exif_transpose(img).convert("RGB")
        with Image.open(Path(image_input)) as img:
            return ImageOps.exif_transpose(img).convert("RGB")

    def predict(self, image_input: str | Path | bytes | Image.Image, top_k: int = 3) -> dict[str, Any]:
        """Run inference on an image and apply confidence + OOD rejection checks."""
        rgb = self._load_rgb_image(image_input)
        tensor = self.eval_transform(rgb).unsqueeze(0).to(self.device)

        with torch.no_grad():
            emb = extract_backbone_embedding(self.model, tensor)
            logits = self.model.classifier(emb)
            probs = F.softmax(logits, dim=1)[0]

            energy = float((-torch.logsumexp(logits, dim=1))[0].item())
            entropy = float((-(probs * torch.log(probs.clamp(min=1e-12))).sum()).item())
            entropy_ratio = entropy / math.log(max(2, self.num_classes))

            max_cos_sim: float | None = None
            if self.centroids is not None:
                emb_norm = F.normalize(emb, p=2, dim=1)
                cos_sims = torch.matmul(emb_norm, self.centroids.T)
                max_cos_sim = float(cos_sims.max(dim=1).values[0].item())

        k = min(top_k, self.num_classes)
        top_probs, top_indices = torch.topk(probs, k=k)
        top_predictions = [
            {
                "class_name": self.classes[int(idx)],
                "probability": round(float(p), 5),
            }
            for p, idx in zip(top_probs.tolist(), top_indices.tolist())
        ]

        best_class = top_predictions[0]["class_name"]
        best_conf = top_predictions[0]["probability"]

        rejection_reasons: list[str] = []
        if best_conf < self.confidence_threshold:
            rejection_reasons.append(f"low_confidence ({best_conf:.3f} < {self.confidence_threshold:.3f})")
        if max_cos_sim is not None and max_cos_sim < self.cos_sim_threshold:
            rejection_reasons.append(f"ood_feature_distance (cos_sim={max_cos_sim:.3f} < {self.cos_sim_threshold:.3f})")
        if self.energy_threshold is not None and energy > self.energy_threshold:
            rejection_reasons.append(f"high_energy_ood (energy={energy:.3f} > {self.energy_threshold:.3f})")
        if entropy_ratio > self.max_entropy_ratio:
            rejection_reasons.append(f"high_entropy (ratio={entropy_ratio:.3f} > {self.max_entropy_ratio:.3f})")

        is_reliable = len(rejection_reasons) == 0

        return {
            "predicted_class": best_class if is_reliable else "Uncertain / Unknown",
            "raw_top_class": best_class,
            "confidence": best_conf,
            "is_reliable": is_reliable,
            "message": "Prediction is reliable." if is_reliable else UNCERTAIN_MESSAGE,
            "top_predictions": top_predictions,
            "ood_diagnostics": {
                "confidence_threshold": self.confidence_threshold,
                "max_cosine_similarity": round(max_cos_sim, 5) if max_cos_sim is not None else None,
                "cos_sim_threshold": self.cos_sim_threshold if max_cos_sim is not None else None,
                "energy_score": round(energy, 5),
                "energy_threshold": self.energy_threshold,
                "entropy_ratio": round(entropy_ratio, 5),
                "rejection_reasons": rejection_reasons,
            },
        }


def predict_leaf_image(
    image_path: str | Path,
    arch: ArchName = "efficientnet_b0",
    confidence_threshold: float | None = None,
) -> dict[str, Any]:
    """Convenience function to predict disease from a single leaf image path."""
    predictor = PlantDiseasePredictor(arch=arch, confidence_threshold=confidence_threshold)
    return predictor.predict(image_path)


def export_to_onnx(arch: ArchName = "efficientnet_b0") -> dict[str, Any]:
    """Export trained PyTorch checkpoint to ONNX and verify numerical parity."""
    device = torch.device("cpu")
    ckpt_path = MODELS_DIR / f"{arch}_best.pth"
    model, ckpt = load_trained_model(ckpt_path, device)
    img_size = int(ckpt.get("preprocessing", {}).get("image_size", IMAGE_SIZE))

    onnx_path = MODELS_DIR / f"{arch}.onnx"
    dummy = torch.randn(1, 3, img_size, img_size, device=device)

    torch.onnx.export(
        model,
        dummy,
        str(onnx_path),
        export_params=True,
        opset_version=18,
        do_constant_folding=True,
        input_names=["input"],
        output_names=["logits"],
        dynamic_axes={"input": {0: "batch_size"}, "logits": {0: "batch_size"}},
    )

    onnx_model = onnx.load(str(onnx_path))
    onnx.checker.check_model(onnx_model)

    # Verify numerical parity between PyTorch and ONNX Runtime
    session = ort.InferenceSession(str(onnx_path), providers=["CPUExecutionProvider"])
    test_input = torch.randn(2, 3, img_size, img_size, device=device)
    with torch.no_grad():
        pt_logits = model(test_input).numpy()
    ort_logits = session.run(["logits"], {"input": test_input.numpy()})[0]

    max_abs_diff = float(np.max(np.abs(pt_logits - ort_logits)))
    pt_preds = np.argmax(pt_logits, axis=1).tolist()
    ort_preds = np.argmax(ort_logits, axis=1).tolist()

    return {
        "arch": arch,
        "onnx_path": str(onnx_path),
        "onnx_size_mb": round(onnx_path.stat().st_size / (1024 * 1024), 2),
        "max_abs_diff": max_abs_diff,
        "predictions_match": pt_preds == ort_preds,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Predict plant leaf disease or export ONNX")
    parser.add_argument("--image", type=str, default=None, help="Path to leaf image")
    parser.add_argument("--arch", type=str, default="efficientnet_b0", choices=["efficientnet_b0", "mobilenet_v3_large"])
    parser.add_argument("--threshold", type=float, default=None)
    parser.add_argument("--export-onnx", action="store_true")
    args = parser.parse_args()

    if args.export_onnx:
        res = export_to_onnx(args.arch)
        print("ONNX export:", res)
    if args.image:
        import json
        out = predict_leaf_image(args.image, arch=args.arch, confidence_threshold=args.threshold)
        print(json.dumps(out, indent=2))
