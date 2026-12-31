import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.config import settings
from app.services.storage_service import (
    _extract_cloudinary_public_id,
    delete_diagnosis_image,
    upload_diagnosis_image,
)


class CloudinaryStorageTests(unittest.TestCase):
    def test_upload_uses_cloudinary_when_configured(self):
        with (
            patch.object(settings, "CLOUDINARY_CLOUD_NAME", "demo-cloud"),
            patch.object(settings, "CLOUDINARY_API_KEY", "demo-key"),
            patch.object(settings, "CLOUDINARY_API_SECRET", "demo-secret"),
            patch("app.services.storage_service.cloudinary.config") as mock_cfg,
            patch(
                "app.services.storage_service.cloudinary.uploader.upload",
                return_value={"secure_url": "https://res.cloudinary.com/demo-cloud/image/upload/v1/agridiag/diagnoses/abc.jpg"},
            ) as mock_upload,
        ):
            url = upload_diagnosis_image(b"fake-image-bytes", "leaf.jpg")
            self.assertEqual(
                url,
                "https://res.cloudinary.com/demo-cloud/image/upload/v1/agridiag/diagnoses/abc.jpg",
            )
            mock_cfg.assert_called_once()
            mock_upload.assert_called_once()

    def test_upload_falls_back_to_local_when_unconfigured(self):
        with (
            patch.object(settings, "CLOUDINARY_URL", ""),
            patch.object(settings, "CLOUDINARY_CLOUD_NAME", ""),
            patch.object(settings, "CLOUDINARY_API_KEY", ""),
            patch.object(settings, "CLOUDINARY_API_SECRET", ""),
            patch("app.services.storage_service.save_upload", return_value="/uploads/local.jpg") as mock_save,
        ):
            url = upload_diagnosis_image(b"fake-image-bytes", "leaf.jpg")
            self.assertEqual(url, "/uploads/local.jpg")
            mock_save.assert_called_once()

    def test_extract_and_delete_cloudinary_public_id(self):
        url = "https://res.cloudinary.com/demo-cloud/image/upload/v1710000000/agridiag/diagnoses/abc123.jpg"
        self.assertEqual(_extract_cloudinary_public_id(url), "agridiag/diagnoses/abc123")
        self.assertIsNone(_extract_cloudinary_public_id("/uploads/local.jpg"))

        with (
            patch.object(settings, "CLOUDINARY_CLOUD_NAME", "demo-cloud"),
            patch.object(settings, "CLOUDINARY_API_KEY", "demo-key"),
            patch.object(settings, "CLOUDINARY_API_SECRET", "demo-secret"),
            patch("app.services.storage_service.cloudinary.config"),
            patch("app.services.storage_service.cloudinary.uploader.destroy") as mock_destroy,
        ):
            delete_diagnosis_image(url)
            mock_destroy.assert_called_once_with("agridiag/diagnoses/abc123", resource_type="image")


if __name__ == "__main__":
    unittest.main()
