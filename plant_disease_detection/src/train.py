"""Two-phase transfer learning training pipeline for EfficientNet-B0 and MobileNetV3."""

from __future__ import annotations

import argparse
import copy
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import torch
import torch.nn as nn
from torch.optim import AdamW
from torch.optim.lr_scheduler import CosineAnnealingLR
from tqdm import tqdm

from src.dataset import create_dataloaders, inspect_dataset
from src.model import (
    ArchName,
    build_model,
    count_parameters,
    freeze_backbone,
    unfreeze_top_backbone_layers,
)
from src.utils import (
    IMAGE_SIZE,
    IMAGENET_MEAN,
    IMAGENET_STD,
    MODELS_DIR,
    OUTPUTS_DIR,
    ensure_dirs,
    get_device,
    save_json,
    set_seed,
)


@dataclass
class TrainConfig:
    arch: ArchName = "efficientnet_b0"
    dataset_root: str | None = None
    val_ratio: float = 0.15
    batch_size: int = 64
    num_workers: int = 0
    seed: int = 42
    image_size: int = IMAGE_SIZE
    head_epochs: int = 4
    finetune_epochs: int = 12
    head_lr: float = 1e-3
    finetune_lr: float = 3e-4
    weight_decay: float = 1e-4
    dropout: float = 0.25
    label_smoothing: float = 0.05
    unfreeze_blocks: int = 3
    early_stopping_patience: int = 4
    confidence_threshold: float = 0.70
    max_train_samples: int | None = None


def _run_epoch(
    model: nn.Module,
    loader: torch.utils.data.DataLoader,
    criterion: nn.Module,
    device: torch.device,
    optimizer: torch.optim.Optimizer | None = None,
    desc: str = "Train",
) -> tuple[float, float]:
    is_train = optimizer is not None
    model.train(is_train)

    running_loss = 0.0
    correct = 0
    total = 0

    ctx = torch.enable_grad() if is_train else torch.no_grad()
    with ctx:
        for images, labels in tqdm(loader, desc=desc, leave=False):
            images = images.to(device, non_blocking=True)
            labels = labels.to(device, non_blocking=True)

            if is_train:
                optimizer.zero_grad(set_to_none=True)

            logits = model(images)
            loss = criterion(logits, labels)

            if is_train:
                loss.backward()
                optimizer.step()

            batch_size = labels.size(0)
            running_loss += loss.item() * batch_size
            preds = logits.argmax(dim=1)
            correct += (preds == labels).sum().item()
            total += batch_size

    avg_loss = running_loss / max(1, total)
    avg_acc = correct / max(1, total)
    return avg_loss, avg_acc


def _plot_training_curves(history: dict[str, list[Any]], arch: str, out_path: Path) -> None:
    epochs = list(range(1, len(history["train_loss"]) + 1))
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(12, 4.8))

    ax1.plot(epochs, history["train_acc"], marker="o", markersize=3, label="Train Accuracy")
    ax1.plot(epochs, history["val_acc"], marker="s", markersize=3, label="Val Accuracy")
    ax1.set_title(f"{arch} - Accuracy")
    ax1.set_xlabel("Epoch")
    ax1.set_ylabel("Accuracy")
    ax1.grid(True, alpha=0.3)
    ax1.legend()

    ax2.plot(epochs, history["train_loss"], marker="o", markersize=3, label="Train Loss")
    ax2.plot(epochs, history["val_loss"], marker="s", markersize=3, label="Val Loss")
    ax2.set_title(f"{arch} - Loss")
    ax2.set_xlabel("Epoch")
    ax2.set_ylabel("Loss")
    ax2.grid(True, alpha=0.3)
    ax2.legend()

    plt.tight_layout()
    fig.savefig(out_path, dpi=150)
    plt.close(fig)


def train_model(cfg: TrainConfig) -> dict[str, Any]:
    """Train and checkpoint the specified model architecture, returning training summary."""
    ensure_dirs()
    set_seed(cfg.seed)
    device = get_device()
    print(f"[{cfg.arch}] Using device: {device}")

    summary_path = OUTPUTS_DIR / "dataset_summary.json"
    if summary_path.exists():
        from src.utils import load_json
        ds_summary = load_json(summary_path)
    else:
        ds_summary = inspect_dataset(cfg.dataset_root, OUTPUTS_DIR, save_visualizations=True)

    corrupted_paths = {item["path"] for item in ds_summary.get("corrupted_files", [])}
    data = create_dataloaders(
        dataset_root=cfg.dataset_root,
        val_ratio=cfg.val_ratio,
        batch_size=cfg.batch_size,
        num_workers=cfg.num_workers,
        seed=cfg.seed,
        image_size=cfg.image_size,
        corrupted_paths=corrupted_paths,
        max_train_samples=cfg.max_train_samples,
    )

    classes: list[str] = data["classes"]
    class_to_idx: dict[str, int] = data["class_to_idx"]
    num_classes = len(classes)
    train_loader = data["train_loader"]
    val_loader = data["val_loader"]
    print(
        f"[{cfg.arch}] Classes={num_classes}, "
        f"Train={data['counts']['train']}, Val={data['counts']['val']}, Test={data['counts']['test']}"
    )

    model = build_model(cfg.arch, num_classes=num_classes, pretrained=True, dropout=cfg.dropout).to(device)
    criterion = nn.CrossEntropyLoss(label_smoothing=cfg.label_smoothing)

    history: dict[str, list[Any]] = {
        "phase": [],
        "train_loss": [],
        "train_acc": [],
        "val_loss": [],
        "val_acc": [],
        "lr": [],
        "epoch_seconds": [],
    }

    best_val_acc = -1.0
    best_val_loss = float("inf")
    best_epoch = 0
    best_weights = copy.deepcopy(model.state_dict())
    ckpt_path = MODELS_DIR / f"{cfg.arch}_best.pth"

    def _save_checkpoint(epoch_num: int, val_acc: float, val_loss: float) -> None:
        torch.save(
            {
                "arch": cfg.arch,
                "epoch": epoch_num,
                "val_acc": val_acc,
                "val_loss": val_loss,
                "num_classes": num_classes,
                "classes": classes,
                "class_to_idx": class_to_idx,
                "model_state_dict": best_weights,
                "config": asdict(cfg),
                "preprocessing": {
                    "image_size": cfg.image_size,
                    "mean": IMAGENET_MEAN,
                    "std": IMAGENET_STD,
                    "color_space": "RGB",
                },
            },
            ckpt_path,
        )

    # Phase 1: Train classification head with frozen backbone
    freeze_backbone(model)
    p1_params = count_parameters(model)
    print(f"[{cfg.arch}] Phase 1 (head only): trainable params = {p1_params['trainable']:,} / {p1_params['total']:,}")

    optimizer_p1 = AdamW(
        [p for p in model.parameters() if p.requires_grad],
        lr=cfg.head_lr,
        weight_decay=cfg.weight_decay,
    )
    scheduler_p1 = CosineAnnealingLR(optimizer_p1, T_max=max(1, cfg.head_epochs))

    epoch_counter = 0
    for ep in range(1, cfg.head_epochs + 1):
        epoch_counter += 1
        t0 = time.perf_counter()
        tr_loss, tr_acc = _run_epoch(model, train_loader, criterion, device, optimizer_p1, desc=f"{cfg.arch} P1 E{ep}")
        val_loss, val_acc = _run_epoch(model, val_loader, criterion, device, optimizer=None, desc=f"{cfg.arch} Val E{ep}")
        scheduler_p1.step()
        elapsed = time.perf_counter() - t0

        history["phase"].append("head")
        history["train_loss"].append(round(tr_loss, 5))
        history["train_acc"].append(round(tr_acc, 5))
        history["val_loss"].append(round(val_loss, 5))
        history["val_acc"].append(round(val_acc, 5))
        history["lr"].append(optimizer_p1.param_groups[0]["lr"])
        history["epoch_seconds"].append(round(elapsed, 2))

        print(
            f"[{cfg.arch}] Epoch {epoch_counter} (head) | "
            f"train_loss={tr_loss:.4f} train_acc={tr_acc:.4f} | "
            f"val_loss={val_loss:.4f} val_acc={val_acc:.4f} ({elapsed:.1f}s)"
        )

        if val_acc > best_val_acc or (val_acc == best_val_acc and val_loss < best_val_loss):
            best_val_acc = val_acc
            best_val_loss = val_loss
            best_epoch = epoch_counter
            best_weights = copy.deepcopy(model.state_dict())
            _save_checkpoint(best_epoch, best_val_acc, best_val_loss)

    # Phase 2: Unfreeze top backbone layers and fine-tune
    if cfg.finetune_epochs > 0:
        unfreeze_top_backbone_layers(model, num_blocks=cfg.unfreeze_blocks)
        p2_params = count_parameters(model)
        print(
            f"[{cfg.arch}] Phase 2 (fine-tune top {cfg.unfreeze_blocks} blocks): "
            f"trainable params = {p2_params['trainable']:,} / {p2_params['total']:,}"
        )

        optimizer_p2 = AdamW(
            [p for p in model.parameters() if p.requires_grad],
            lr=cfg.finetune_lr,
            weight_decay=cfg.weight_decay,
        )
        scheduler_p2 = CosineAnnealingLR(optimizer_p2, T_max=max(1, cfg.finetune_epochs))
        no_improve_epochs = 0

        for ep in range(1, cfg.finetune_epochs + 1):
            epoch_counter += 1
            t0 = time.perf_counter()
            tr_loss, tr_acc = _run_epoch(model, train_loader, criterion, device, optimizer_p2, desc=f"{cfg.arch} P2 E{ep}")
            val_loss, val_acc = _run_epoch(model, val_loader, criterion, device, optimizer=None, desc=f"{cfg.arch} Val E{ep}")
            scheduler_p2.step()
            elapsed = time.perf_counter() - t0

            history["phase"].append("finetune")
            history["train_loss"].append(round(tr_loss, 5))
            history["train_acc"].append(round(tr_acc, 5))
            history["val_loss"].append(round(val_loss, 5))
            history["val_acc"].append(round(val_acc, 5))
            history["lr"].append(optimizer_p2.param_groups[0]["lr"])
            history["epoch_seconds"].append(round(elapsed, 2))

            print(
                f"[{cfg.arch}] Epoch {epoch_counter} (finetune) | "
                f"train_loss={tr_loss:.4f} train_acc={tr_acc:.4f} | "
                f"val_loss={val_loss:.4f} val_acc={val_acc:.4f} ({elapsed:.1f}s)"
            )

            if val_acc > best_val_acc or (val_acc == best_val_acc and val_loss < best_val_loss):
                best_val_acc = val_acc
                best_val_loss = val_loss
                best_epoch = epoch_counter
                best_weights = copy.deepcopy(model.state_dict())
                _save_checkpoint(best_epoch, best_val_acc, best_val_loss)
                no_improve_epochs = 0
            else:
                no_improve_epochs += 1
                if no_improve_epochs >= cfg.early_stopping_patience:
                    print(f"[{cfg.arch}] Early stopping triggered at epoch {epoch_counter}.")
                    break

    # Restore best weights
    model.load_state_dict(best_weights)
    _save_checkpoint(best_epoch, best_val_acc, best_val_loss)

    history_path = OUTPUTS_DIR / f"{cfg.arch}_history.json"
    save_json(history, history_path)
    _plot_training_curves(history, cfg.arch, OUTPUTS_DIR / f"{cfg.arch}_training_curves.png")

    metadata = {
        "arch": cfg.arch,
        "num_classes": num_classes,
        "classes": classes,
        "class_to_idx": class_to_idx,
        "idx_to_class": {str(i): c for i, c in enumerate(classes)},
        "best_epoch": best_epoch,
        "best_val_acc": round(best_val_acc, 5),
        "best_val_loss": round(best_val_loss, 5),
        "checkpoint_path": str(ckpt_path),
        "confidence_threshold": cfg.confidence_threshold,
        "preprocessing": {
            "image_size": cfg.image_size,
            "mean": IMAGENET_MEAN,
            "std": IMAGENET_STD,
            "color_space": "RGB",
        },
        "train_config": asdict(cfg),
    }
    save_json(metadata, MODELS_DIR / f"{cfg.arch}_metadata.json")
    print(f"[{cfg.arch}] Best model restored from epoch {best_epoch} (val_acc={best_val_acc:.4f}) -> {ckpt_path}")
    return metadata


def parse_args() -> TrainConfig:
    parser = argparse.ArgumentParser(description="Train Plant Leaf Disease Classifier")
    parser.add_argument("--arch", type=str, default="efficientnet_b0", choices=["efficientnet_b0", "mobilenet_v3_large"])
    parser.add_argument("--dataset-root", type=str, default=None)
    parser.add_argument("--val-ratio", type=float, default=0.15)
    parser.add_argument("--batch-size", type=int, default=64)
    parser.add_argument("--num-workers", type=int, default=0)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--head-epochs", type=int, default=4)
    parser.add_argument("--finetune-epochs", type=int, default=12)
    parser.add_argument("--head-lr", type=float, default=1e-3)
    parser.add_argument("--finetune-lr", type=float, default=3e-4)
    parser.add_argument("--unfreeze-blocks", type=int, default=3)
    parser.add_argument("--patience", type=int, default=4)
    parser.add_argument("--max-train-samples", type=int, default=None)
    args = parser.parse_args()
    return TrainConfig(
        arch=args.arch,
        dataset_root=args.dataset_root,
        val_ratio=args.val_ratio,
        batch_size=args.batch_size,
        num_workers=args.num_workers,
        seed=args.seed,
        head_epochs=args.head_epochs,
        finetune_epochs=args.finetune_epochs,
        head_lr=args.head_lr,
        finetune_lr=args.finetune_lr,
        unfreeze_blocks=args.unfreeze_blocks,
        early_stopping_patience=args.patience,
        max_train_samples=args.max_train_samples,
    )


if __name__ == "__main__":
    config = parse_args()
    train_model(config)
