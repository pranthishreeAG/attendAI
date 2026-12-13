import unittest
from unittest.mock import patch

from face_recognition.encoding import (
    FaceProcessingError,
    extract_face_embeddings_with_diagnostics,
    generate_embedding,
    validate_embedding,
)


class EmbeddingValidationTests(unittest.TestCase):
    def test_accepts_128_finite_numeric_values(self):
        vector = validate_embedding([0.1] * 128)

        self.assertEqual(len(vector), 128)
        self.assertTrue(all(isinstance(value, float) for value in vector))

    def test_rejects_incorrect_dimensions(self):
        for size in (127, 129):
            with self.subTest(size=size):
                with self.assertRaises(FaceProcessingError):
                    validate_embedding([0.1] * size)

    def test_rejects_non_numeric_and_non_finite_values(self):
        invalid_values = (
            "not-a-number",
            True,
            float("nan"),
            float("inf"),
            float("-inf"),
        )
        for invalid_value in invalid_values:
            with self.subTest(invalid_value=invalid_value):
                vector = [0.1] * 128
                vector[0] = invalid_value
                with self.assertRaises(FaceProcessingError):
                    validate_embedding(vector)

    @patch("face_recognition.encoding._represent")
    def test_enrollment_rejects_invalid_embedding(self, represent):
        represent.return_value = ([{"embedding": [0.1] * 127}], {})

        with self.assertRaisesRegex(FaceProcessingError, "128 finite numeric values"):
            generate_embedding("student.jpg")

    @patch("face_recognition.encoding._represent")
    def test_enrollment_returns_validated_embedding(self, represent):
        represent.return_value = ([{"embedding": [0.1] * 128}], {})

        vector = generate_embedding("student.jpg")

        self.assertEqual(len(vector), 128)
        self.assertTrue(all(isinstance(value, float) for value in vector))


class EncodingDiagnosticsTests(unittest.TestCase):
    @patch("face_recognition.encoding._load_deepface")
    def test_counts_detection_rejections_and_usable_faces(self, load_deepface):
        load_deepface.return_value.represent.return_value = [
            {
                "embedding": [0.1] * 128,
                "face_confidence": 0.9,
                "facial_area": {"x": 3, "y": 4, "w": 30, "h": 40},
            },
            {
                "embedding": [0.1] * 128,
                "face_confidence": 0,
                "facial_area": {"x": 0, "y": 0, "w": 40, "h": 40},
            },
            {
                "embedding": [0.1] * 32,
                "face_confidence": 0.8,
                "facial_area": {"x": 1, "y": 2, "w": 19, "h": 40},
            },
            {
                "embedding": [0.1] * 8,
                "face_confidence": 0.8,
                "facial_area": {"x": 1, "y": 2, "w": 40, "h": 40},
            },
            {"facial_area": {"x": 0, "y": 0, "w": 40, "h": 40}},
        ]

        faces, counts = extract_face_embeddings_with_diagnostics("room.jpg")

        self.assertEqual(counts["deepface_detections"], 5)
        self.assertEqual(counts["zero_confidence_rejections"], 1)
        self.assertEqual(counts["undersized_rejections"], 1)
        self.assertEqual(counts["invalid_face_results"], 1)
        self.assertEqual(counts["invalid_embedding_rejections"], 1)
        self.assertEqual(counts["usable_faces"], 1)
        self.assertEqual(len(faces), 1)
        self.assertEqual(faces[0]["facial_area"]["w"], 30)

    @patch("face_recognition.encoding._represent")
    def test_skips_invalid_dimension_and_non_finite_embeddings(self, represent):
        represent.return_value = (
            [
                {"embedding": [0.1] * 127, "facial_area": {"w": 40, "h": 40}},
                {
                    "embedding": [float("nan")] + [0.1] * 127,
                    "facial_area": {"w": 40, "h": 40},
                },
                {
                    "embedding": [float("inf")] + [0.1] * 127,
                    "facial_area": {"w": 40, "h": 40},
                },
                {
                    "embedding": [float("-inf")] + [0.1] * 127,
                    "facial_area": {"w": 40, "h": 40},
                },
                {"embedding": [0.1] * 128, "facial_area": {"w": 40, "h": 40}},
            ],
            {
                "deepface_detections": 5,
                "zero_confidence_rejections": 0,
                "undersized_rejections": 0,
                "invalid_face_results": 0,
                "invalid_embedding_rejections": 0,
                "usable_faces": 0,
            },
        )

        faces, counts = extract_face_embeddings_with_diagnostics("room.jpg")

        self.assertEqual(len(faces), 1)
        self.assertEqual(len(faces[0]["embedding"]), 128)
        self.assertEqual(counts["invalid_embedding_rejections"], 4)


if __name__ == "__main__":
    unittest.main()
