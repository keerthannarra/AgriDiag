import asyncio
import io
import os
import sys
import unittest
import uuid
from unittest.mock import AsyncMock, patch

from PIL import Image

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.errors import InvalidImageError, UnsupportedImageError
from app.ml.inference import load_custom_model, parse_prediction, run_custom_inference
from app.services.diagnosis_service import process_diagnosis


class CustomModelTests(unittest.TestCase):
    def test_custom_model_loads_efficientnet_b0_with_38_classes(self):
        bundle = load_custom_model()
        self.assertEqual(bundle.arch, "efficientnet_b0")
        self.assertEqual(len(bundle.classes), 38)
        self.assertFalse(bundle.model.training)
        self.assertIsNotNone(bundle.centroids)

    def test_parse_prediction_formats_all_38_classes(self):
        bundle = load_custom_model()
        for cls_name in bundle.classes:
            parsed = parse_prediction([{"label": cls_name, "score": 0.95}])
            self.assertEqual(parsed["label"], cls_name)
            self.assertNotEqual(parsed["plant"], "Unknown")
            self.assertFalse(parsed["is_low_confidence"])
            self.assertEqual(parsed["is_healthy"], "healthy" in cls_name.lower())

    def test_custom_inference_rejects_uniform_blank_image_as_inconclusive(self):
        buf = io.BytesIO()
        Image.new("RGBA", (300, 300), (128, 128, 128, 255)).save(buf, format="PNG")
        output = asyncio.run(run_custom_inference(buf.getvalue()))
        self.assertEqual(len(output["predictions"]), 5)
        parsed = parse_prediction(output)
        self.assertTrue(parsed["is_low_confidence"])

    def test_process_diagnosis_pipeline_end_to_end_with_stub_db(self):
        buf = io.BytesIO()
        Image.new("RGB", (224, 224), (34, 139, 34)).save(buf, format="PNG")

        class StubSession:
            def __init__(self):
                self.saved = []

            def add(self, obj):
                if not getattr(obj, "id", None):
                    obj.id = uuid.uuid4()
                self.saved.append(obj)

            async def scalar(self, _stmt):
                return None

            async def commit(self):
                return None

            async def refresh(self, _obj):
                return None

        session = StubSession()
        with patch("app.services.diagnosis_service.upload_diagnosis_image", return_value="https://res.cloudinary.com/demo/image/upload/leaf.png"):
            result = asyncio.run(
                process_diagnosis(
                    image_bytes=buf.getvalue(),
                    filename="leaf.png",
                    user_id=uuid.uuid4(),
                    session=session,
                )
            )
        self.assertEqual(result["image_url"], "https://res.cloudinary.com/demo/image/upload/leaf.png")
        self.assertIn("%", result["confidence_pct"])
        self.assertEqual(len(result["raw_predictions"]), 5)
        self.assertFalse(result["_mock"])

    def test_invalid_and_unsupported_images_raise_safe_errors(self):
        class DummySession:
            pass

        with self.assertRaises(InvalidImageError):
            asyncio.run(process_diagnosis(b"not-an-image", "bad.jpg", uuid.uuid4(), DummySession()))

        buf = io.BytesIO()
        Image.new("RGB", (32, 32), (0, 255, 0)).save(buf, format="GIF")
        with self.assertRaises(UnsupportedImageError):
            asyncio.run(process_diagnosis(buf.getvalue(), "leaf.gif", uuid.uuid4(), DummySession()))


if __name__ == "__main__":
    unittest.main()
