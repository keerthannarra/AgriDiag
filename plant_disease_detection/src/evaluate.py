"""Test-set evaluation, confusion analysis, OOD calibration, and model comparison."""

from __future__ import annotations

import argparse
import time
from pathlib import Path
from typing import Any

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import seaborn as sns
from PIL import Image, ImageOps
from sklearn.metrics import (
    accuracy_score,
    classification_report,
    confusion_matrix,
    precision_recall_fscore_support,
)
import torch
import torch.nn.functional as F

from src.dataset import create_dataloaders
from src.model import ArchName, build_model, extract_backbone_embedding
from src.utils import MODELS_DIR, OUTPUTS_DIR, get_device, load_json, save_json, set_seed


def load_trained_model(
    ckpt_path: str | Path, device: torch.device
) -> tuple[torch.nn.Module, dict[str, Any]]:
    """Load a saved checkpoint and reconstruct the model."""
    ckpt = torch.load(ckpt_path, map_location=device, weights_only=False)
    arch: ArchName = ckpt["arch"]
    num_classes: int = ckpt["num_classes"]
    dropout: float = ckpt.get("config", {}).get("dropout", 0.25)
    model = build_model(arch=arch, num_classes=num_classes, pretrained=False, dropout=dropout)
    model.load_state_dict(ckpt["model_state_dict"])
    model.to(device)
    model.eval()
    return model, ckpt


def calibrate_ood_detector(
    model: torch.nn.Module,
    val_loader: torch.utils.data.DataLoader,
    num_classes: int,
    device: torch.device,
) -> dict[str, Any]:
    """Compute class feature centroids and OOD thresholds on the validation set."""
    model.eval()
    sums = None
    counts = torch.zeros(num_classes, dtype=torch.long)
    all_embs: list[torch.Tensor] = []
    all_labels: list[torch.Tensor] = []
    all_msp: list[torch.Tensor] = []
    all_energy: list[torch.Tensor] = []

    with torch.no_grad():
        for images, labels in val_loader:
            images = images.to(device)
            emb = extract_backbone_embedding(model, images)
            emb_norm = F.normalize(emb, p=2, dim=1)
            logits = model.classifier(emb)
            probs = F.softmax(logits, dim=1)
            msp, _ = probs.max(dim=1)
            energy = -torch.logsumexp(logits, dim=1)

            if sums is None:
                sums = torch.zeros(num_classes, emb_norm.size(1), dtype=torch.float32)

            emb_cpu = emb_norm.cpu()
            for c in range(num_classes):
                mask = labels == c
                if mask.any():
                    sums[c] += emb_cpu[mask].sum(dim=0)
                    counts[c] += mask.sum()

            all_embs.append(emb_cpu)
            all_labels.append(labels)
            all_msp.append(msp.cpu())
            all_energy.append(energy.cpu())

    centroids = F.normalize(sums / counts.clamp(min=1).unsqueeze(1), p=2, dim=1)
    embs_cat = torch.cat(all_embs, dim=0)
    cos_sims = torch.matmul(embs_cat, centroids.T)
    max_cos, _ = cos_sims.max(dim=1)

    msp_np = torch.cat(all_msp).numpy()
    energy_np = torch.cat(all_energy).numpy()
    cos_np = max_cos.numpy()

    # Set conservative OOD thresholds at the 1st/99th percentile of in-distribution validation data
    return {
        "centroids": centroids.tolist(),
        "cos_sim_threshold": round(float(np.percentile(cos_np, 1.0)), 4),
        "energy_threshold": round(float(np.percentile(energy_np, 99.0)), 4),
        "val_msp_p05": round(float(np.percentile(msp_np, 5.0)), 4),
        "val_cos_sim_p01": round(float(np.percentile(cos_np, 1.0)), 4),
        "val_cos_sim_mean": round(float(np.mean(cos_np)), 4),
        "val_energy_p99": round(float(np.percentile(energy_np, 99.0)), 4),
    }


def _plot_confusion_matrix(cm: np.ndarray, classes: list[str], arch: str, out_path: Path) -> None:
    fig_size = max(12, len(classes) * 0.42)
    fig, ax = plt.subplots(figsize=(fig_size, fig_size * 0.88))
    cm_norm = cm.astype(float) / np.maximum(cm.sum(axis=1, keepdims=True), 1)
    sns.heatmap(
        cm_norm,
        cmap="Greens",
        xticklabels=classes,
        yticklabels=classes,
        cbar_kws={"label": "Recall (Row-Normalized)"},
        ax=ax,
    )
    ax.set_xlabel("Predicted Class", fontsize=11)
    ax.set_ylabel("True Class", fontsize=11)
    ax.set_title(f"{arch} - Normalized Confusion Matrix (Test Set)", fontsize=13)
    plt.xticks(rotation=90, fontsize=7)
    plt.yticks(rotation=0, fontsize=7)
    plt.tight_layout()
    fig.savefig(out_path, dpi=150)
    plt.close(fig)


def _plot_prediction_samples(
    records: list[Any],
    y_true: np.ndarray,
    y_pred: np.ndarray,
    y_conf: np.ndarray,
    classes: list[str],
    correct: bool,
    out_path: Path,
    title: str,
    max_items: int = 12,
) -> None:
    if correct:
        indices = np.where(y_true == y_pred)[0]
    else:
        indices = np.where(y_true != y_pred)[0]

    if len(indices) == 0:
        fig, ax = plt.subplots(figsize=(6, 2))
        ax.text(0.5, 0.5, f"No {'correct' if correct else 'incorrect'} samples found.", ha="center", va="center")
        ax.axis("off")
        fig.savefig(out_path, dpi=150)
        plt.close(fig)
        return

    chosen = indices[:max_items]
    cols = 4
    rows = int(np.ceil(len(chosen) / cols))
    fig, axes = plt.subplots(rows, cols, figsize=(cols * 3.2, rows * 3.4))
    axes_flat = np.array(axes).reshape(-1)
    for idx, ax in enumerate(axes_flat):
        ax.axis("off")
        if idx >= len(chosen):
            continue
        sample_idx = int(chosen[idx])
        rec = records[sample_idx]
        with Image.open(rec.path) as img:
            rgb = ImageOps.exif_transpose(img).convert("RGB").resize((224, 224))
            ax.imshow(rgb)
        t_name = classes[int(y_true[sample_idx])].replace("___", "\n")
        p_name = classes[int(y_pred[sample_idx])].replace("___", "\n")
        conf = y_conf[sample_idx]
        color = "#1b5e20" if correct else "#b71c1c"
        ax.set_title(f"T: {t_name}\nP: {p_name} ({conf:.2%})", fontsize=7.5, color=color)
    fig.suptitle(title, fontsize=12)
    plt.tight_layout()
    fig.savefig(out_path, dpi=150, bbox_inches="tight")
    plt.close(fig)


def evaluate_model(
    arch: ArchName,
    dataset_root: str | None = None,
    batch_size: int = 64,
    seed: int = 42,
) -> dict[str, Any]:
    """Evaluate a trained model checkpoint on the untouched test dataset."""
    set_seed(seed)
    device = get_device()
    ckpt_path = MODELS_DIR / f"{arch}_best.pth"
    if not ckpt_path.exists():
        raise FileNotFoundError(f"Checkpoint not found: {ckpt_path}")

    model, ckpt = load_trained_model(ckpt_path, device)
    classes: list[str] = ckpt["classes"]
    num_classes = len(classes)

    summary_path = OUTPUTS_DIR / "dataset_summary.json"
    corrupted_paths: set[str] = set()
    if summary_path.exists():
        ds_summary = load_json(summary_path)
        corrupted_paths = {item["path"] for item in ds_summary.get("corrupted_files", [])}

    data = create_dataloaders(
        dataset_root=dataset_root,
        val_ratio=ckpt.get("config", {}).get("val_ratio", 0.15),
        batch_size=batch_size,
        seed=seed,
        corrupted_paths=corrupted_paths,
    )
    val_loader = data["val_loader"]
    test_loader = data["test_loader"]
    test_records = data["test_dataset"].records

    # Calibrate OOD detector on validation set (never test set!)
    ood_stats = calibrate_ood_detector(model, val_loader, num_classes, device)
    meta_path = MODELS_DIR / f"{arch}_metadata.json"
    if meta_path.exists():
        metadata = load_json(meta_path)
    else:
        metadata = {"arch": arch, "classes": classes, "class_to_idx": ckpt["class_to_idx"]}
    metadata["ood_calibration"] = ood_stats

    # Run inference on untouched test set
    all_preds: list[int] = []
    all_labels: list[int] = []
    all_confs: list[float] = []

    with torch.no_grad():
        for images, labels in test_loader:
            images = images.to(device)
            logits = model(images)
            probs = F.softmax(logits, dim=1)
            confs, preds = probs.max(dim=1)
            all_preds.extend(preds.cpu().tolist())
            all_labels.extend(labels.tolist())
            all_confs.extend(confs.cpu().tolist())

    y_true = np.array(all_labels)
    y_pred = np.array(all_preds)
    y_conf = np.array(all_confs)

    acc = float(accuracy_score(y_true, y_pred))
    macro_p, macro_r, macro_f1, _ = precision_recall_fscore_support(
        y_true, y_pred, average="macro", zero_division=0
    )
    weighted_p, weighted_r, weighted_f1, _ = precision_recall_fscore_support(
        y_true, y_pred, average="weighted", zero_division=0
    )

    report_text = classification_report(y_true, y_pred, target_names=classes, digits=4, zero_division=0)
    report_dict = classification_report(
        y_true, y_pred, target_names=classes, digits=4, output_dict=True, zero_division=0
    )
    cm = confusion_matrix(y_true, y_pred, labels=list(range(num_classes)))

    # Identify most frequently confused class pairs
    confused_pairs = []
    for i in range(num_classes):
        for j in range(num_classes):
            if i != j and cm[i, j] > 0:
                confused_pairs.append({
                    "true_class": classes[i],
                    "predicted_class": classes[j],
                    "count": int(cm[i, j]),
                })
    confused_pairs.sort(key=lambda x: x["count"], reverse=True)

    # Single-image inference time benchmark (100 images)
    bench_count = min(100, len(data["test_dataset"]))
    single_times_ms: list[float] = []
    with torch.no_grad():
        # Warmup
        warm_x, _ = data["test_dataset"][0]
        _ = model(warm_x.unsqueeze(0).to(device))
        for idx in range(bench_count):
            x, _ = data["test_dataset"][idx]
            x_in = x.unsqueeze(0).to(device)
            t0 = time.perf_counter()
            _ = model(x_in)
            if device.type == "cuda":
                torch.cuda.synchronize()
            single_times_ms.append((time.perf_counter() - t0) * 1000.0)

    model_size_mb = round(ckpt_path.stat().st_size / (1024 * 1024), 2)
    mean_inf_ms = round(float(np.mean(single_times_ms)), 2)

    # Save reports and plots
    (OUTPUTS_DIR / f"{arch}_classification_report.txt").write_text(report_text, encoding="utf-8")
    save_json(report_dict, OUTPUTS_DIR / f"{arch}_classification_report.json")
    pd.DataFrame(cm, index=classes, columns=classes).to_csv(OUTPUTS_DIR / f"{arch}_confusion_matrix.csv")
    _plot_confusion_matrix(cm, classes, arch, OUTPUTS_DIR / f"{arch}_confusion_matrix.png")
    _plot_prediction_samples(
        test_records, y_true, y_pred, y_conf, classes,
        correct=True,
        out_path=OUTPUTS_DIR / f"{arch}_correct_predictions.png",
        title=f"{arch} - Sample Correct Predictions (Test Set)",
    )
    _plot_prediction_samples(
        test_records, y_true, y_pred, y_conf, classes,
        correct=False,
        out_path=OUTPUTS_DIR / f"{arch}_incorrect_predictions.png",
        title=f"{arch} - Sample Incorrect Predictions (Test Set)",
    )

    eval_summary = {
        "arch": arch,
        "test_samples": len(y_true),
        "test_accuracy": round(acc, 5),
        "macro_precision": round(float(macro_p), 5),
        "macro_recall": round(float(macro_r), 5),
        "macro_f1": round(float(macro_f1), 5),
        "weighted_precision": round(float(weighted_p), 5),
        "weighted_recall": round(float(weighted_r), 5),
        "weighted_f1": round(float(weighted_f1), 5),
        "mean_inference_ms": mean_inf_ms,
        "model_size_mb": model_size_mb,
        "top_confused_pairs": confused_pairs[:15],
    }
    save_json(eval_summary, OUTPUTS_DIR / f"{arch}_evaluation.json")

    metadata["evaluation_metrics"] = eval_summary
    save_json(metadata, meta_path)

    print(
        f"[{arch}] Test Accuracy={acc:.4f} | Macro F1={macro_f1:.4f} | "
        f"Inf={mean_inf_ms:.2f} ms/img | Size={model_size_mb:.2f} MB"
    )
    return eval_summary


def compare_models(arches: list[ArchName] | None = None) -> list[dict[str, Any]]:
    """Build a side-by-side comparison table from saved evaluation JSONs."""
    arches = arches or ["efficientnet_b0", "mobilenet_v3_large"]
    rows: list[dict[str, Any]] = []
    for arch in arches:
        eval_path = OUTPUTS_DIR / f"{arch}_evaluation.json"
        if eval_path.exists():
            rows.append(load_json(eval_path))

    if not rows:
        return []

    save_json(rows, OUTPUTS_DIR / "model_comparison.json")
    lines = [
        "# Model Comparison (Untouched Test Set)",
        "",
        "| Model | Accuracy | Macro Precision | Macro Recall | Macro F1 | Mean Inference (ms/img) | Model Size (MB) |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for r in rows:
        lines.append(
            f"| `{r['arch']}` | {r['test_accuracy']:.4f} | {r['macro_precision']:.4f} | "
            f"{r['macro_recall']:.4f} | {r['macro_f1']:.4f} | {r['mean_inference_ms']:.2f} | {r['model_size_mb']:.2f} |"
        )
    (OUTPUTS_DIR / "model_comparison.md").write_text("\n".join(lines), encoding="utf-8")
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Evaluate trained plant disease models")
    parser.add_argument("--arch", type=str, default="efficientnet_b0", choices=["efficientnet_b0", "mobilenet_v3_large"])
    parser.add_argument("--dataset-root", type=str, default=None)
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()

    evaluate_model(args.arch, dataset_root=args.dataset_root)
    if args.compare:
        compare_models()
