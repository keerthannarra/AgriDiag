"""Grad-CAM explainability for Plant Leaf Disease Detection models."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from PIL import Image, ImageOps
import torch
import torch.nn.functional as F

from src.dataset import get_transforms
from src.model import ArchName, get_gradcam_target_layer
from src.utils import IMAGE_SIZE, OUTPUTS_DIR


class GradCAM:
    """Gradient-weighted Class Activation Mapping (Grad-CAM)."""

    def __init__(self, model: torch.nn.Module, target_layer: torch.nn.Module):
        self.model = model
        self.target_layer = target_layer
        self.activations: torch.Tensor | None = None
        self.gradients: torch.Tensor | None = None
        self._handles: list[Any] = []
        self._register_hooks()

    def _register_hooks(self) -> None:
        def forward_hook(_module: torch.nn.Module, _inp: Any, out: torch.Tensor) -> None:
            self.activations = out.detach()

        def backward_hook(_module: torch.nn.Module, _grad_in: Any, grad_out: tuple[torch.Tensor, ...]) -> None:
            self.gradients = grad_out[0].detach()

        self._handles.append(self.target_layer.register_forward_hook(forward_hook))
        self._handles.append(self.target_layer.register_full_backward_hook(backward_hook))

    def remove_hooks(self) -> None:
        for h in self._handles:
            h.remove()
        self._handles.clear()

    def generate(
        self, input_tensor: torch.Tensor, target_class: int | None = None
    ) -> tuple[np.ndarray, int, float]:
        """Generate a [0, 1] Grad-CAM heatmap for `input_tensor` (1, C, H, W)."""
        self.model.eval()
        self.model.zero_grad(set_to_none=True)

        logits = self.model(input_tensor)
        probs = F.softmax(logits, dim=1)
        if target_class is None:
            target_class = int(logits.argmax(dim=1).item())
        confidence = float(probs[0, target_class].item())

        score = logits[0, target_class]
        score.backward()

        if self.activations is None or self.gradients is None:
            raise RuntimeError("Grad-CAM hooks did not capture activations/gradients.")

        weights = self.gradients.mean(dim=(2, 3), keepdim=True)
        cam = (weights * self.activations).sum(dim=1, keepdim=True)
        cam = F.relu(cam)
        cam = F.interpolate(
            cam,
            size=(input_tensor.size(2), input_tensor.size(3)),
            mode="bilinear",
            align_corners=False,
        )
        cam_np = cam.squeeze().cpu().numpy()
        cam_min, cam_max = cam_np.min(), cam_np.max()
        if cam_max - cam_min > 1e-8:
            cam_np = (cam_np - cam_min) / (cam_max - cam_min)
        else:
            cam_np = np.zeros_like(cam_np)
        return cam_np, target_class, confidence


def save_gradcam_visualizations(
    model: torch.nn.Module,
    arch: ArchName,
    image_path: str | Path,
    classes: list[str],
    device: torch.device,
    out_dir: str | Path = OUTPUTS_DIR / "gradcam",
    stem: str | None = None,
    alpha: float = 0.45,
) -> dict[str, Any]:
    """Generate and save original, Grad-CAM heatmap, and combined overlay images."""
    img_path = Path(image_path)
    save_dir = Path(out_dir)
    save_dir.mkdir(parents=True, exist_ok=True)
    file_stem = stem or img_path.stem

    _, eval_tf = get_transforms(IMAGE_SIZE)
    with Image.open(img_path) as img:
        rgb_img = ImageOps.exif_transpose(img).convert("RGB").resize((IMAGE_SIZE, IMAGE_SIZE))

    input_tensor = eval_tf(rgb_img).unsqueeze(0).to(device)
    target_layer = get_gradcam_target_layer(model, arch)
    gradcam = GradCAM(model, target_layer)
    try:
        cam_map, pred_idx, confidence = gradcam.generate(input_tensor)
    finally:
        gradcam.remove_hooks()

    orig_np = np.asarray(rgb_img, dtype=np.float32) / 255.0
    jet_rgba = matplotlib.colormaps["jet"](cam_map)
    heatmap_np = jet_rgba[:, :, :3].astype(np.float32)
    combined_np = np.clip((1.0 - alpha) * orig_np + alpha * heatmap_np, 0.0, 1.0)

    orig_out = save_dir / f"{file_stem}_original.png"
    heat_out = save_dir / f"{file_stem}_heatmap.png"
    comb_out = save_dir / f"{file_stem}_combined.png"
    panel_out = save_dir / f"{file_stem}_panel.png"

    Image.fromarray((orig_np * 255).astype(np.uint8)).save(orig_out)
    Image.fromarray((heatmap_np * 255).astype(np.uint8)).save(heat_out)
    Image.fromarray((combined_np * 255).astype(np.uint8)).save(comb_out)

    pred_class = classes[pred_idx]
    fig, axes = plt.subplots(1, 3, figsize=(11.5, 4.0))
    axes[0].imshow(orig_np)
    axes[0].set_title("Original Leaf")
    axes[1].imshow(heatmap_np)
    axes[1].set_title("Grad-CAM Heatmap")
    axes[2].imshow(combined_np)
    axes[2].set_title(f"Overlay: {pred_class.replace('___', ' - ')}\n({confidence:.2%})")
    for ax in axes:
        ax.axis("off")
    plt.tight_layout()
    fig.savefig(panel_out, dpi=150, bbox_inches="tight")
    plt.close(fig)

    return {
        "predicted_class": pred_class,
        "confidence": round(confidence, 5),
        "original_path": str(orig_out),
        "heatmap_path": str(heat_out),
        "combined_path": str(comb_out),
        "panel_path": str(panel_out),
    }
