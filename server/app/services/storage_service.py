import io
import logging
import re
import uuid

import cloudinary
import cloudinary.uploader

from app.config import settings
from app.ml.preprocessing import save_upload

logger = logging.getLogger("agridiag.storage")


def _configure_cloudinary() -> None:
    if settings.CLOUDINARY_URL:
        cloudinary.config(cloudinary_url=settings.CLOUDINARY_URL, secure=True)
    else:
        cloudinary.config(
            cloud_name=settings.CLOUDINARY_CLOUD_NAME,
            api_key=settings.CLOUDINARY_API_KEY,
            api_secret=settings.CLOUDINARY_API_SECRET,
            secure=True,
        )


def upload_diagnosis_image(image_bytes: bytes, filename: str) -> str:
    """Upload a diagnosis leaf image to Cloudinary and return its HTTPS URL.

    Falls back to local disk storage when Cloudinary credentials are not configured.
    """
    if not settings.is_cloudinary_configured:
        return save_upload(image_bytes, settings.UPLOAD_DIR, filename)

    _configure_cloudinary()
    public_id = uuid.uuid4().hex
    result = cloudinary.uploader.upload(
        io.BytesIO(image_bytes),
        folder=settings.CLOUDINARY_FOLDER,
        public_id=public_id,
        resource_type="image",
        overwrite=False,
    )
    secure_url = result.get("secure_url")
    if not secure_url:
        raise RuntimeError("Cloudinary upload did not return a secure_url.")
    return secure_url


def _extract_cloudinary_public_id(image_url: str) -> str | None:
    if not image_url or "res.cloudinary.com" not in image_url:
        return None
    match = re.search(r"/image/upload/(?:v\d+/)?(.+?)(?:\.[a-zA-Z0-9]+)?$", image_url)
    return match.group(1) if match else None


def delete_diagnosis_image(image_url: str) -> None:
    """Best-effort deletion of a diagnosis image from Cloudinary."""
    if not settings.is_cloudinary_configured:
        return
    public_id = _extract_cloudinary_public_id(image_url)
    if not public_id:
        return
    try:
        _configure_cloudinary()
        cloudinary.uploader.destroy(public_id, resource_type="image")
    except Exception as exc:
        logger.warning("Failed to delete Cloudinary image %s: %s", public_id, exc)
