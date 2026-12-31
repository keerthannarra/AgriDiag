"""Model architectures (EfficientNet-B0 and MobileNetV3-Large) with transfer learning."""

from __future__ import annotations

from typing import Literal

import torch
import torch.nn as nn
from torchvision import models

ArchName = Literal["efficientnet_b0", "mobilenet_v3_large"]


def build_model(
    arch: ArchName,
    num_classes: int,
    pretrained: bool = True,
    dropout: float = 0.25,
) -> nn.Module:
    """Build EfficientNet-B0 or MobileNetV3-Large with a custom classification head."""
    if arch == "efficientnet_b0":
        weights = models.EfficientNet_B0_Weights.IMAGENET1K_V1 if pretrained else None
        model = models.efficientnet_b0(weights=weights)
        in_features = model.classifier[1].in_features
        model.classifier = nn.Sequential(
            nn.Dropout(p=dropout, inplace=True),
            nn.Linear(in_features, num_classes),
        )
        return model

    if arch == "mobilenet_v3_large":
        weights = models.MobileNet_V3_Large_Weights.IMAGENET1K_V2 if pretrained else None
        model = models.mobilenet_v3_large(weights=weights)
        in_features = model.classifier[3].in_features
        model.classifier[2] = nn.Dropout(p=dropout, inplace=True)
        model.classifier[3] = nn.Linear(in_features, num_classes)
        return model

    raise ValueError(f"Unsupported architecture: {arch}. Choose 'efficientnet_b0' or 'mobilenet_v3_large'.")


def freeze_backbone(model: nn.Module) -> None:
    """Freeze all feature extractor layers, leaving only the classifier head trainable."""
    for param in model.features.parameters():
        param.requires_grad = False
    for param in model.classifier.parameters():
        param.requires_grad = True


def unfreeze_top_backbone_layers(model: nn.Module, num_blocks: int = 3) -> None:
    """Unfreeze the last `num_blocks` stages/blocks of `model.features` for fine-tuning."""
    for param in model.features.parameters():
        param.requires_grad = False
    total_blocks = len(model.features)
    start_idx = max(0, total_blocks - num_blocks)
    for idx in range(start_idx, total_blocks):
        for param in model.features[idx].parameters():
            param.requires_grad = True
    for param in model.classifier.parameters():
        param.requires_grad = True


def count_parameters(model: nn.Module) -> dict[str, int]:
    """Return total and trainable parameter counts."""
    total = sum(p.numel() for p in model.parameters())
    trainable = sum(p.numel() for p in model.parameters() if p.requires_grad)
    return {"total": total, "trainable": trainable}


def get_gradcam_target_layer(model: nn.Module, arch: ArchName) -> nn.Module:
    """Return the last convolutional feature block for Grad-CAM."""
    if arch in ("efficientnet_b0", "mobilenet_v3_large"):
        return model.features[-1]
    raise ValueError(f"Unsupported architecture for Grad-CAM: {arch}")


def extract_backbone_embedding(model: nn.Module, x: torch.Tensor) -> torch.Tensor:
    """Extract pooled penultimate feature embedding before the final classification layer."""
    feats = model.features(x)
    pooled = model.avgpool(feats)
    return torch.flatten(pooled, 1)
