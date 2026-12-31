"""Shared utilities, constants, and path helpers."""

from __future__ import annotations

import json
import os
import random
from pathlib import Path
from typing import Any

import numpy as np
import torch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
WORKSPACE_ROOT = PROJECT_ROOT.parent
DEFAULT_DATASET_CANDIDATES = [
    PROJECT_ROOT / "dataset",
    WORKSPACE_ROOT / "Plant_Disease Detection",
    WORKSPACE_ROOT / "Plant_Disease_Dataset",
]
MODELS_DIR = PROJECT_ROOT / "models"
OUTPUTS_DIR = PROJECT_ROOT / "outputs"

IMAGE_SIZE = 224
IMAGENET_MEAN = [0.485, 0.456, 0.406]
IMAGENET_STD = [0.229, 0.224, 0.225]
VALID_IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp", ".webp", ".tif", ".tiff"}


def resolve_dataset_root(dataset_root: str | Path | None = None) -> Path:
    """Resolve the dataset root directory containing 'train' and 'test' folders."""
    if dataset_root is not None:
        path = Path(dataset_root).resolve()
        if (path / "train").is_dir() and (path / "test").is_dir():
            return path
        raise FileNotFoundError(
            f"Dataset root '{path}' must contain 'train' and 'test' subdirectories."
        )

    for candidate in DEFAULT_DATASET_CANDIDATES:
        if (candidate / "train").is_dir() and (candidate / "test").is_dir():
            return candidate.resolve()

    raise FileNotFoundError(
        "Could not locate dataset root containing 'train' and 'test' folders. "
        f"Checked: {[str(c) for c in DEFAULT_DATASET_CANDIDATES]}"
    )


def set_seed(seed: int = 42) -> None:
    """Set random seeds for reproducibility across Python, NumPy, and PyTorch."""
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)


def get_device() -> torch.device:
    """Return CUDA device if available, otherwise CPU."""
    if torch.cuda.is_available():
        return torch.device("cuda")
    cpu_count = os.cpu_count() or 4
    torch.set_num_threads(max(1, min(cpu_count, 12)))
    return torch.device("cpu")


def save_json(data: Any, path: str | Path) -> Path:
    """Save JSON-serializable data to disk."""
    out_path = Path(path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    return out_path


def load_json(path: str | Path) -> Any:
    """Load JSON data from disk."""
    with Path(path).open("r", encoding="utf-8") as f:
        return json.load(f)


def ensure_dirs() -> None:
    """Ensure standard output and model directories exist."""
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
