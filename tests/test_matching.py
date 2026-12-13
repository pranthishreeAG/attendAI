import json
import unittest

from face_recognition.encoding import cosine_distance, confidence_percent, RECOGNITION_THRESHOLD
from face_recognition.recognition import match_detected_faces


def as_embedding(values):
    return values + [0.0] * (128 - len(values))


def student(student_id, vector):
    return {
        "student_id": student_id,
        "name": f"Student {student_id}",
        "usn": f"USN{student_id}",
        "embeddings": [{"vector": as_embedding(vector), "model_name": "Facenet"}],
    }


class MatchingTests(unittest.TestCase):
    def test_identical_vectors_have_zero_distance(self):
        vector = [1.0, 0.0, 0.0, 1.0]
        self.assertAlmostEqual(cosine_distance(vector, vector), 0.0)

    def test_opposite_vectors_are_far_apart(self):
        self.assertAlmostEqual(cosine_distance([1.0, 0.0], [-1.0, 0.0]), 2.0)

    def test_confident_match_is_recognized_once(self):
        enrolled = [student(1, [1.0, 0.0, 0.0]), student(2, [0.0, 1.0, 0.0])]
        detected = [
            {"embedding": as_embedding([1.0, 0.0, 0.0]), "face_index": 0, "source_image": "a.jpg"},
            {"embedding": as_embedding([0.99, 0.01, 0.0]), "face_index": 1, "source_image": "a.jpg"},
            {"embedding": as_embedding([0.0, 0.0, 1.0]), "face_index": 2, "source_image": "a.jpg"},
        ]
        result = match_detected_faces(detected, enrolled, threshold=0.40)
        recognized_ids = [item["student_id"] for item in result["recognized_students"]]
        self.assertEqual(recognized_ids, [1])
        self.assertEqual(len(result["duplicate_faces"]), 1)
        self.assertEqual(len(result["unrecognized_faces"]), 1)
        self.assertTrue(result["review_required"])

    def test_borderline_distance_stays_uncertain(self):
        # Cosine distance near the Facenet threshold must not count as a confident match.
        enrolled = [student(7, [1.0, 0.0])]
        # A vector at about 0.35 cosine distance is inside the threshold but inside the uncertain band.
        detected = [{
            "embedding": as_embedding([0.65, 0.76]),
            "face_index": 0,
            "source_image": "room.jpg",
        }]
        distance = cosine_distance([1.0, 0.0], [0.65, 0.76])
        self.assertGreaterEqual(distance, RECOGNITION_THRESHOLD * 0.75)
        self.assertLess(distance, RECOGNITION_THRESHOLD)
        result = match_detected_faces(detected, enrolled, threshold=RECOGNITION_THRESHOLD)
        self.assertEqual(result["recognized_students"], [])
        self.assertEqual(len(result["uncertain_matches"]), 1)
        self.assertGreater(confidence_percent(distance), 0)

    def test_different_model_is_ignored(self):
        enrolled = [{
            "student_id": 3,
            "name": "Asha",
            "usn": "CS001",
            "embeddings": [{"vector": as_embedding([1.0, 0.0]), "model_name": "ArcFace"}],
        }]
        detected = [{
            "embedding": as_embedding([1.0, 0.0]),
            "face_index": 0,
            "source_image": "room.jpg",
        }]
        result = match_detected_faces(detected, enrolled, threshold=0.40)
        self.assertEqual(result["recognized_students"], [])
        self.assertEqual(len(result["unrecognized_faces"]), 1)

    def test_unknown_face_keeps_coordinates_for_review(self):
        area = {"x": 12, "y": 24, "w": 80, "h": 96}
        detected = [{
            "embedding": as_embedding([1.0, 0.0]),
            "face_index": 3,
            "source_image": "room.jpg",
            "facial_area": area,
        }]

        result = match_detected_faces(detected, [], threshold=0.40)

        self.assertEqual(result["unrecognized_faces"][0]["facial_area"], area)

    def test_face_diagnostics_include_size_distance_and_outcome(self):
        enrolled = [student(1, [1.0, 0.0]), student(2, [-0.5, 0.8660254037844386])]
        detected = [
            {
                "embedding": as_embedding([1.0, 0.0]),
                "face_index": 0,
                "facial_area": {"w": 40, "h": 50},
            },
            {
                "embedding": as_embedding([-0.984807753012208, 0.17364817766693028]),
                "face_index": 1,
                "facial_area": {"w": 30, "h": 35},
            },
            {
                "embedding": as_embedding([-1.0, 0.0]),
                "face_index": 2,
                "facial_area": {"w": 24, "h": 28},
            },
        ]

        result = match_detected_faces(detected, enrolled)

        diagnostics = {face["face_index"]: face for face in result["face_diagnostics"]}
        self.assertEqual(diagnostics[0]["outcome"], "recognized")
        self.assertEqual(diagnostics[0]["nearest_distance"], 0.0)
        self.assertEqual((diagnostics[0]["width"], diagnostics[0]["height"]), (40, 50))
        self.assertEqual(diagnostics[1]["outcome"], "uncertain")
        self.assertEqual(diagnostics[2]["outcome"], "unknown")

    def test_invalid_stored_embeddings_are_skipped(self):
        enrolled = [{
            "student_id": 8,
            "name": "Student 8",
            "usn": "USN8",
            "embeddings": [
                {"vector": "{malformed-json", "model_name": "Facenet"},
                {"vector": json.dumps([0.1] * 127), "model_name": "Facenet"},
                {
                    "vector": json.dumps([0.1] * 127 + ["not-numeric"]),
                    "model_name": "Facenet",
                },
                {
                    "vector": json.dumps([float("nan")] + [0.1] * 127),
                    "model_name": "Facenet",
                },
                {
                    "vector": json.dumps([float("inf")] + [0.1] * 127),
                    "model_name": "Facenet",
                },
                {"vector": as_embedding([1.0, 0.0]), "model_name": "ArcFace"},
                {"vector": as_embedding([1.0, 0.0]), "model_name": None},
            ],
        }]
        detected = [{
            "embedding": as_embedding([1.0, 0.0]),
            "face_index": 0,
            "source_image": "room.jpg",
        }]

        result = match_detected_faces(detected, enrolled)

        self.assertEqual(result["recognized_students"], [])
        self.assertEqual(len(result["unrecognized_faces"]), 1)

    def test_malformed_stored_embedding_does_not_break_valid_match(self):
        enrolled = [student(9, [1.0, 0.0])]
        enrolled[0]["embeddings"].insert(
            0,
            {"vector": "{malformed-json", "model_name": "Facenet"},
        )
        detected = [{
            "embedding": as_embedding([1.0, 0.0]),
            "face_index": 0,
            "source_image": "room.jpg",
        }]

        result = match_detected_faces(detected, enrolled)

        self.assertEqual(len(result["recognized_students"]), 1)
        self.assertEqual(result["recognized_students"][0]["student_id"], 9)


if __name__ == "__main__":
    unittest.main()
