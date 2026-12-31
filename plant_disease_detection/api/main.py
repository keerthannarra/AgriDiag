"""FastAPI service exposing POST /predict for plant leaf disease detection."""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from PIL import Image, UnidentifiedImageError
from pydantic import BaseModel

from src.model import ArchName
from src.predict import PlantDiseasePredictor
from src.utils import VALID_IMAGE_EXTENSIONS

MAX_FILE_SIZE_BYTES = 10 * 1024 * 1024  # 10 MB
ALLOWED_CONTENT_TYPES = {
    "image/jpeg",
    "image/jpg",
    "image/png",
    "image/bmp",
    "image/webp",
    "image/tiff",
}

_predictor: PlantDiseasePredictor | None = None


class TopPredictionItem(BaseModel):
    class_name: str
    probability: float


class PredictResponse(BaseModel):
    predicted_disease: str
    raw_top_class: str
    confidence: float
    is_reliable: bool
    message: str
    top_predictions: list[TopPredictionItem]
    model_arch: str
    ood_diagnostics: dict[str, Any]


def get_predictor() -> PlantDiseasePredictor:
    global _predictor
    if _predictor is None:
        arch: ArchName = os.getenv("PLANT_MODEL_ARCH", "efficientnet_b0")  # type: ignore[assignment]
        thresh_env = os.getenv("PLANT_CONFIDENCE_THRESHOLD")
        thresh = float(thresh_env) if thresh_env is not None else None
        _predictor = PlantDiseasePredictor(arch=arch, confidence_threshold=thresh)
    return _predictor


@asynccontextmanager
async def lifespan(_app: FastAPI):
    try:
        get_predictor()
    except FileNotFoundError:
        # Allow app import/startup even before model training is complete
        pass
    yield


app = FastAPI(
    title="Plant Leaf Disease Detection API",
    description=(
        "Deep learning inference service for Farmer, Agriculturist, and Scientist workflows. "
        "Detects plant leaf diseases and flags uncertain or non-leaf images."
    ),
    version="1.0.0",
    lifespan=lifespan,
)


@app.get("/health")
def health() -> dict[str, Any]:
    """Health check endpoint."""
    try:
        pred = get_predictor()
        return {
            "status": "ok",
            "model_loaded": True,
            "arch": pred.arch,
            "num_classes": pred.num_classes,
            "confidence_threshold": pred.confidence_threshold,
        }
    except FileNotFoundError as exc:
        return {"status": "degraded", "model_loaded": False, "detail": str(exc)}


@app.post("/predict", response_model=PredictResponse)
async def predict(
    file: UploadFile = File(...),
    confidence_threshold: float | None = Query(default=None, ge=0.0, le=1.0),
) -> PredictResponse:
    """Predict plant disease from an uploaded leaf image."""
    if not file.filename:
        raise HTTPException(status_code=400, detail="Uploaded file must have a filename.")

    ext = os.path.splitext(file.filename)[1].lower()
    if ext and ext not in VALID_IMAGE_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file extension '{ext}'. Supported: {sorted(VALID_IMAGE_EXTENSIONS)}",
        )

    if file.content_type and file.content_type.lower() not in ALLOWED_CONTENT_TYPES:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported content type '{file.content_type}'. Please upload a valid image.",
        )

    raw_bytes = await file.read()
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="Uploaded image file is empty.")
    if len(raw_bytes) > MAX_FILE_SIZE_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"File size ({len(raw_bytes)} bytes) exceeds maximum allowed ({MAX_FILE_SIZE_BYTES} bytes).",
        )

    try:
        predictor = get_predictor()
    except FileNotFoundError as exc:
        raise HTTPException(status_code=503, detail=f"Model not ready: {exc}") from exc

    if confidence_threshold is not None:
        predictor.confidence_threshold = confidence_threshold

    try:
        result = predictor.predict(raw_bytes, top_k=3)
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise HTTPException(status_code=400, detail=f"Invalid or corrupted image file: {exc}") from exc

    return PredictResponse(
        predicted_disease=result["predicted_class"],
        raw_top_class=result["raw_top_class"],
        confidence=result["confidence"],
        is_reliable=result["is_reliable"],
        message=result["message"],
        top_predictions=[TopPredictionItem(**item) for item in result["top_predictions"]],
        model_arch=predictor.arch,
        ood_diagnostics=result["ood_diagnostics"],
    )
