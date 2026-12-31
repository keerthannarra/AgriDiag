"""Dataset inspection, validation, preprocessing, and DataLoader creation."""

from __future__ import annotations

import hashlib
import math
import os
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from PIL import Image, ImageOps
from sklearn.model_selection import train_test_split
import torch
from torch.utils.data import DataLoader, Dataset
from torchvision import transforms

from src.utils import (
    IMAGE_SIZE,
    IMAGENET_MEAN,
    IMAGENET_STD,
    OUTPUTS_DIR,
    VALID_IMAGE_EXTENSIONS,
    resolve_dataset_root,
    save_json,
)


@dataclass
class ImageRecord:
    path: Path
    label: int
    class_name: str


class LeafImageDataset(Dataset):
    """PyTorch Dataset for plant leaf images with guaranteed RGB conversion."""

    def __init__(self, records: list[ImageRecord], transform: transforms.Compose | None = None):
        self.records = records
        self.transform = transform

    def __len__(self) -> int:
        return len(self.records)

    def __getitem__(self, idx: int) -> tuple[torch.Tensor, int]:
        rec = self.records[idx]
        with Image.open(rec.path) as img:
            img = ImageOps.exif_transpose(img).convert("RGB")
            if self.transform is not None:
                tensor = self.transform(img)
            else:
                tensor = transforms.ToTensor()(img)
        return tensor, rec.label


def get_transforms(image_size: int = IMAGE_SIZE) -> tuple[transforms.Compose, transforms.Compose]:
    """Return (train_transform, eval_transform) matching pretrained ImageNet expectations."""
    train_transform = transforms.Compose([
        transforms.RandomResizedCrop(image_size, scale=(0.8, 1.0), ratio=(0.9, 1.1)),
        transforms.RandomHorizontalFlip(p=0.5),
        transforms.RandomRotation(degrees=15),
        transforms.ColorJitter(brightness=0.2, contrast=0.2),
        transforms.ToTensor(),
        transforms.Normalize(mean=IMAGENET_MEAN, std=IMAGENET_STD),
    ])

    eval_transform = transforms.Compose([
        transforms.Resize((image_size, image_size)),
        transforms.ToTensor(),
        transforms.Normalize(mean=IMAGENET_MEAN, std=IMAGENET_STD),
    ])
    return train_transform, eval_transform


def discover_classes(dataset_root: Path) -> tuple[list[str], dict[str, Any]]:
    """Discover class folders from train and test and verify label alignment."""
    train_dir = dataset_root / "train"
    test_dir = dataset_root / "test"

    train_classes = sorted([d.name for d in train_dir.iterdir() if d.is_dir()])
    test_classes = sorted([d.name for d in test_dir.iterdir() if d.is_dir()])

    train_set = set(train_classes)
    test_set = set(test_classes)

    only_in_train = sorted(train_set - test_set)
    only_in_test = sorted(test_set - train_set)
    matched_classes = sorted(train_set & test_set)

    alignment = {
        "train_class_count": len(train_classes),
        "test_class_count": len(test_classes),
        "matched_class_count": len(matched_classes),
        "labels_match_exactly": len(only_in_train) == 0 and len(only_in_test) == 0,
        "only_in_train": only_in_train,
        "only_in_test": only_in_test,
    }
    return matched_classes, alignment


def _compute_dhash(img: Image.Image, hash_size: int = 8) -> str:
    """Compute a 64-bit difference hash (dHash) on a grayscale image."""
    gray = img.convert("L").resize((hash_size + 1, hash_size), Image.Resampling.BILINEAR)
    pixels = np.asarray(gray, dtype=np.int16)
    diff = pixels[:, 1:] > pixels[:, :-1]
    bits = "".join("1" if b else "0" for b in diff.flatten())
    return f"{int(bits, 2):016x}"


def _inspect_single_file(args: tuple[Path, str, str]) -> dict[str, Any]:
    """Validate one image file and compute its exact SHA-256 and perceptual dHash."""
    path, split, class_name = args
    ext = path.suffix.lower()
    if ext not in VALID_IMAGE_EXTENSIONS:
        return {
            "path": str(path),
            "split": split,
            "class_name": class_name,
            "valid": False,
            "reason": f"non_image_extension:{ext}",
        }

    try:
        raw_bytes = path.read_bytes()
        sha256 = hashlib.sha256(raw_bytes).hexdigest()
        with Image.open(path) as img:
            img.verify()
        with Image.open(path) as img:
            rgb = ImageOps.exif_transpose(img).convert("RGB")
            width, height = rgb.size
            dhash = _compute_dhash(rgb)
        return {
            "path": str(path),
            "split": split,
            "class_name": class_name,
            "valid": True,
            "width": width,
            "height": height,
            "sha256": sha256,
            "dhash": dhash,
        }
    except Exception as exc:
        return {
            "path": str(path),
            "split": split,
            "class_name": class_name,
            "valid": False,
            "reason": f"corrupted:{type(exc).__name__}:{exc}",
        }


def _scan_split(split_dir: Path, split_name: str, classes: list[str]) -> list[tuple[Path, str, str]]:
    tasks: list[tuple[Path, str, str]] = []
    for cls_name in classes:
        cls_dir = split_dir / cls_name
        if not cls_dir.is_dir():
            continue
        for item in cls_dir.iterdir():
            if item.is_file():
                tasks.append((item, split_name, cls_name))
    return tasks


def inspect_dataset(
    dataset_root: str | Path | None = None,
    outputs_dir: str | Path = OUTPUTS_DIR,
    save_visualizations: bool = True,
) -> dict[str, Any]:
    """Run comprehensive dataset audit, duplicate/corruption checks, and save reports/plots."""
    root = resolve_dataset_root(dataset_root)
    out_dir = Path(outputs_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    classes, alignment = discover_classes(root)
    tasks = _scan_split(root / "train", "train", classes) + _scan_split(root / "test", "test", classes)

    workers = min(16, (os.cpu_count() or 4) * 2)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(_inspect_single_file, tasks, chunksize=64))

    corrupted: list[dict[str, Any]] = []
    train_counts: Counter[str] = Counter()
    test_counts: Counter[str] = Counter()
    train_valid_by_class: dict[str, list[Path]] = defaultdict(list)
    test_valid_by_class: dict[str, list[Path]] = defaultdict(list)

    train_sha: dict[str, list[dict[str, Any]]] = defaultdict(list)
    test_sha: dict[str, list[dict[str, Any]]] = defaultdict(list)
    train_dhash: dict[str, list[dict[str, Any]]] = defaultdict(list)
    test_dhash: dict[str, list[dict[str, Any]]] = defaultdict(list)

    widths: list[int] = []
    heights: list[int] = []

    for r in results:
        if not r["valid"]:
            corrupted.append(r)
            continue
        widths.append(r["width"])
        heights.append(r["height"])
        cls_name = r["class_name"]
        p = Path(r["path"])
        if r["split"] == "train":
            train_counts[cls_name] += 1
            train_valid_by_class[cls_name].append(p)
            train_sha[r["sha256"]].append(r)
            train_dhash[r["dhash"]].append(r)
        else:
            test_counts[cls_name] += 1
            test_valid_by_class[cls_name].append(p)
            test_sha[r["sha256"]].append(r)
            test_dhash[r["dhash"]].append(r)

    # Exact duplicate / overlap checks
    exact_train_test_hashes = set(train_sha.keys()) & set(test_sha.keys())
    exact_overlap_examples = []
    exact_overlap_test_files = 0
    for h in sorted(exact_train_test_hashes):
        exact_overlap_test_files += len(test_sha[h])
        if len(exact_overlap_examples) < 20:
            exact_overlap_examples.append({
                "sha256": h,
                "train_sample": train_sha[h][0]["path"],
                "train_class": train_sha[h][0]["class_name"],
                "test_sample": test_sha[h][0]["path"],
                "test_class": test_sha[h][0]["class_name"],
            })

    exact_within_train = sum(len(v) - 1 for v in train_sha.values() if len(v) > 1)
    exact_within_test = sum(len(v) - 1 for v in test_sha.values() if len(v) > 1)

    near_train_test_hashes = set(train_dhash.keys()) & set(test_dhash.keys())
    near_overlap_test_files = sum(len(test_dhash[h]) for h in near_train_test_hashes)

    # Distribution & imbalance statistics
    train_vals = [train_counts[c] for c in classes]
    test_vals = [test_counts[c] for c in classes]
    total_train = sum(train_vals)
    total_test = sum(test_vals)

    per_class = []
    for c in classes:
        tr = train_counts[c]
        te = test_counts[c]
        per_class.append({
            "class_name": c,
            "train_count": tr,
            "test_count": te,
            "total_count": tr + te,
            "train_pct": round(100.0 * tr / total_train, 3) if total_train else 0.0,
            "test_pct": round(100.0 * te / total_test, 3) if total_test else 0.0,
        })

    train_min = min(train_vals) if train_vals else 0
    train_max = max(train_vals) if train_vals else 0
    imbalance_ratio = round(train_max / train_min, 2) if train_min > 0 else float("inf")

    summary: dict[str, Any] = {
        "dataset_root": str(root),
        "num_classes": len(classes),
        "classes": classes,
        "label_alignment": alignment,
        "total_valid_images": total_train + total_test,
        "train_valid_images": total_train,
        "test_valid_images": total_test,
        "corrupted_count": len(corrupted),
        "corrupted_files": corrupted[:50],
        "class_distribution": {
            "train_min": train_min,
            "train_max": train_max,
            "train_mean": round(float(np.mean(train_vals)), 2) if train_vals else 0.0,
            "train_median": round(float(np.median(train_vals)), 2) if train_vals else 0.0,
            "train_imbalance_ratio": imbalance_ratio,
            "is_imbalanced": imbalance_ratio >= 2.0,
        },
        "image_dimensions": {
            "min_width": min(widths) if widths else 0,
            "max_width": max(widths) if widths else 0,
            "min_height": min(heights) if heights else 0,
            "max_height": max(heights) if heights else 0,
            "most_common_size": Counter(zip(widths, heights)).most_common(3),
        },
        "duplicates_and_overlap": {
            "exact_train_test_overlapping_hashes": len(exact_train_test_hashes),
            "exact_train_test_overlapping_test_files": exact_overlap_test_files,
            "exact_duplicates_within_train": exact_within_train,
            "exact_duplicates_within_test": exact_within_test,
            "perceptual_dhash_train_test_overlapping_hashes": len(near_train_test_hashes),
            "perceptual_dhash_train_test_overlapping_test_files": near_overlap_test_files,
            "exact_overlap_examples": exact_overlap_examples,
        },
        "per_class": per_class,
    }

    save_json(summary, out_dir / "dataset_summary.json")
    _write_markdown_summary(summary, out_dir / "dataset_summary.md")

    if save_visualizations and classes:
        _plot_class_distribution(classes, train_vals, test_vals, out_dir / "class_distribution.png")
        _plot_sample_images(classes, train_valid_by_class, out_dir / "sample_images.png")

    return summary


def _write_markdown_summary(summary: dict[str, Any], path: Path) -> None:
    dist = summary["class_distribution"]
    dup = summary["duplicates_and_overlap"]
    align = summary["label_alignment"]
    lines = [
        "# Dataset Summary",
        "",
        f"- **Dataset Root**: `{summary['dataset_root']}`",
        f"- **Classes Discovered**: {summary['num_classes']}",
        f"- **Train/Test Label Match**: {align['labels_match_exactly']}",
        f"- **Total Valid Images**: {summary['total_valid_images']:,} (Train: {summary['train_valid_images']:,}, Test: {summary['test_valid_images']:,})",
        f"- **Corrupted / Unreadable Files**: {summary['corrupted_count']}",
        f"- **Train Class Count Range**: min={dist['train_min']}, max={dist['train_max']}, mean={dist['train_mean']}, imbalance ratio={dist['train_imbalance_ratio']}x",
        f"- **Exact Train/Test Overlap (SHA-256)**: {dup['exact_train_test_overlapping_hashes']} hashes ({dup['exact_train_test_overlapping_test_files']} test files)",
        f"- **Exact Within-Split Duplicates**: train={dup['exact_duplicates_within_train']}, test={dup['exact_duplicates_within_test']}",
        f"- **Perceptual dHash Train/Test Overlap**: {dup['perceptual_dhash_train_test_overlapping_hashes']} hashes ({dup['perceptual_dhash_train_test_overlapping_test_files']} test files)",
        "",
        "## Per-Class Counts",
        "",
        "| # | Class | Train | Test | Total | Train % |",
        "|---:|---|---:|---:|---:|---:|",
    ]
    for idx, row in enumerate(summary["per_class"], start=1):
        lines.append(
            f"| {idx} | `{row['class_name']}` | {row['train_count']} | {row['test_count']} | {row['total_count']} | {row['train_pct']:.2f}% |"
        )
    path.write_text("\n".join(lines), encoding="utf-8")


def _plot_class_distribution(
    classes: list[str], train_vals: list[int], test_vals: list[int], out_path: Path
) -> None:
    y = np.arange(len(classes))
    fig_h = max(8, len(classes) * 0.34)
    fig, ax = plt.subplots(figsize=(12, fig_h))
    ax.barh(y + 0.18, train_vals, height=0.36, label="Train", color="#2e7d32")
    ax.barh(y - 0.18, test_vals, height=0.36, label="Test", color="#81c784")
    ax.set_yticks(y)
    ax.set_yticklabels(classes, fontsize=8)
    ax.invert_yaxis()
    ax.set_xlabel("Number of Images")
    ax.set_title("Plant Disease Dataset Class Distribution (Train vs Test)")
    ax.legend()
    plt.tight_layout()
    fig.savefig(out_path, dpi=150)
    plt.close(fig)


def _plot_sample_images(
    classes: list[str], train_valid_by_class: dict[str, list[Path]], out_path: Path
) -> None:
    cols = 6
    rows = math.ceil(len(classes) / cols)
    fig, axes = plt.subplots(rows, cols, figsize=(cols * 2.6, rows * 2.8))
    axes_flat = np.array(axes).reshape(-1)
    for idx, ax in enumerate(axes_flat):
        ax.axis("off")
        if idx >= len(classes):
            continue
        cls_name = classes[idx]
        paths = sorted(train_valid_by_class.get(cls_name, []))
        if not paths:
            continue
        with Image.open(paths[0]) as img:
            rgb = ImageOps.exif_transpose(img).convert("RGB").resize((224, 224))
            ax.imshow(rgb)
        short_name = cls_name.replace("___", "\n").replace("_", " ")
        ax.set_title(short_name, fontsize=7.5)
    fig.suptitle("Sample Leaf Image from Every Class", fontsize=13, y=1.002)
    plt.tight_layout()
    fig.savefig(out_path, dpi=150, bbox_inches="tight")
    plt.close(fig)


def load_valid_records(
    dataset_root: Path,
    classes: list[str],
    corrupted_paths: set[str] | None = None,
) -> tuple[list[ImageRecord], list[ImageRecord]]:
    """Load valid ImageRecord lists for train and test splits."""
    corrupted_paths = corrupted_paths or set()
    class_to_idx = {c: i for i, c in enumerate(classes)}

    def _collect(split: str) -> list[ImageRecord]:
        records: list[ImageRecord] = []
        split_dir = dataset_root / split
        for cls_name in classes:
            cls_dir = split_dir / cls_name
            if not cls_dir.is_dir():
                continue
            for p in sorted(cls_dir.iterdir()):
                if (
                    p.is_file()
                    and p.suffix.lower() in VALID_IMAGE_EXTENSIONS
                    and str(p) not in corrupted_paths
                ):
                    records.append(ImageRecord(path=p, label=class_to_idx[cls_name], class_name=cls_name))
        return records

    return _collect("train"), _collect("test")


def create_dataloaders(
    dataset_root: str | Path | None = None,
    val_ratio: float = 0.15,
    batch_size: int = 32,
    num_workers: int = 0,
    seed: int = 42,
    image_size: int = IMAGE_SIZE,
    corrupted_paths: set[str] | None = None,
    max_train_samples: int | None = None,
) -> dict[str, Any]:
    """Create stratified train/val DataLoaders from train/ and keep test/ untouched."""
    root = resolve_dataset_root(dataset_root)
    classes, alignment = discover_classes(root)
    if not alignment["labels_match_exactly"]:
        raise ValueError(f"Train/test class mismatch detected: {alignment}")

    train_records, test_records = load_valid_records(root, classes, corrupted_paths=corrupted_paths)

    labels = [r.label for r in train_records]
    indices = np.arange(len(train_records))
    train_idx, val_idx = train_test_split(
        indices,
        test_size=val_ratio,
        stratify=labels,
        random_state=seed,
    )

    tr_recs = [train_records[i] for i in train_idx]
    val_recs = [train_records[i] for i in val_idx]

    if max_train_samples is not None and max_train_samples < len(tr_recs):
        tr_labels = [r.label for r in tr_recs]
        sub_idx, _ = train_test_split(
            np.arange(len(tr_recs)),
            train_size=max_train_samples,
            stratify=tr_labels,
            random_state=seed,
        )
        tr_recs = [tr_recs[i] for i in sub_idx]

    # Verify zero path leakage between train, val, and test
    tr_paths = {str(r.path) for r in tr_recs}
    val_paths = {str(r.path) for r in val_recs}
    te_paths = {str(r.path) for r in test_records}
    assert tr_paths.isdisjoint(val_paths), "Data leakage between train and val!"
    assert tr_paths.isdisjoint(te_paths), "Data leakage between train and test!"
    assert val_paths.isdisjoint(te_paths), "Data leakage between val and test!"

    train_tf, eval_tf = get_transforms(image_size=image_size)
    train_ds = LeafImageDataset(tr_recs, transform=train_tf)
    val_ds = LeafImageDataset(val_recs, transform=eval_tf)
    test_ds = LeafImageDataset(test_records, transform=eval_tf)

    pin_memory = torch.cuda.is_available()
    train_loader = DataLoader(
        train_ds, batch_size=batch_size, shuffle=True, num_workers=num_workers, pin_memory=pin_memory
    )
    val_loader = DataLoader(
        val_ds, batch_size=batch_size, shuffle=False, num_workers=num_workers, pin_memory=pin_memory
    )
    test_loader = DataLoader(
        test_ds, batch_size=batch_size, shuffle=False, num_workers=num_workers, pin_memory=pin_memory
    )

    return {
        "train_loader": train_loader,
        "val_loader": val_loader,
        "test_loader": test_loader,
        "train_dataset": train_ds,
        "val_dataset": val_ds,
        "test_dataset": test_ds,
        "classes": classes,
        "class_to_idx": {c: i for i, c in enumerate(classes)},
        "counts": {
            "train": len(tr_recs),
            "val": len(val_recs),
            "test": len(test_records),
        },
    }


if __name__ == "__main__":
    summary = inspect_dataset()
    print(f"Classes: {summary['num_classes']}")
    print(f"Labels match: {summary['label_alignment']['labels_match_exactly']}")
    print(
        f"Valid images: {summary['total_valid_images']} "
        f"(train={summary['train_valid_images']}, test={summary['test_valid_images']})"
    )
    print(f"Corrupted: {summary['corrupted_count']}")
    print(f"Imbalance ratio: {summary['class_distribution']['train_imbalance_ratio']}x")
    print(
        f"Exact train/test overlap: "
        f"{summary['duplicates_and_overlap']['exact_train_test_overlapping_test_files']} test files"
    )
