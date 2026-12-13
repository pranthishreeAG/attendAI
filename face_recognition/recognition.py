"""Compare classroom faces with stored student embeddings.

Each detected face becomes a number vector. That vector is compared with the
vectors saved for students in the same classroom. The smallest cosine distance
wins. A match is kept only when the distance is below the Facenet threshold.
"""

import json
import logging
from pathlib import Path

from face_recognition.encoding import (
    MODEL_NAME,
    RECOGNITION_THRESHOLD,
    UNCERTAIN_RATIO,
    FaceProcessingError,
    confidence_percent,
    cosine_distance,
    extract_face_embeddings_with_diagnostics,
    validate_embedding,
)

logger = logging.getLogger(__name__)


def _as_vector(value):
    if isinstance(value, str):
        value = json.loads(value)
    return validate_embedding(value)


def nearest_student(face_vector, enrolled_students):
    """Find the stored embedding with the smallest cosine distance."""
    best = None
    for student in enrolled_students:
        embeddings = student.get("embeddings", [])
        if not isinstance(embeddings, (list, tuple)):
            logger.warning(
                "Skipping malformed stored embeddings for student %s",
                student.get("student_id"),
            )
            continue
        for stored in embeddings:
            if not isinstance(stored, dict) or stored.get("model_name") != MODEL_NAME:
                # Vectors from a different model are not comparable.
                continue
            try:
                stored_vector = _as_vector(stored.get("vector"))
            except (json.JSONDecodeError, FaceProcessingError):
                logger.warning(
                    "Skipping invalid stored embedding for student %s",
                    student.get("student_id"),
                )
                continue
            distance = cosine_distance(face_vector, stored_vector)
            if best is None or distance < best["distance"]:
                best = {
                    "student_id": student["student_id"],
                    "name": student["name"],
                    "usn": student["usn"],
                    "distance": distance,
                }
    return best


def match_detected_faces(detected_faces, enrolled_students, threshold=RECOGNITION_THRESHOLD):
    """Assign each detected face to at most one student.

    Confident matches become recognized students.
    Borderline matches are uncertain and must not be marked present automatically.
    A second face for a student who was already chosen is reported as a duplicate.
    """
    uncertain_cutoff = threshold * UNCERTAIN_RATIO
    candidates = []

    for face in detected_faces:
        nearest = nearest_student(face["embedding"], enrolled_students)
        candidates.append(
            {
                "source_image": face.get("source_image"),
                "face_index": face["face_index"],
                "facial_area": face.get("facial_area"),
                "nearest": nearest,
            }
        )

    candidates.sort(
        key=lambda item: item["nearest"]["distance"] if item["nearest"] else 999
    )

    used_students = set()
    recognized = []
    uncertain = []
    unknown = []
    duplicates = []
    face_diagnostics = []

    def add_diagnostic(candidate, outcome, distance):
        area = candidate.get("facial_area") or {}
        face_diagnostics.append(
            {
                "face_index": candidate["face_index"],
                "width": int(area.get("w", 0)),
                "height": int(area.get("h", 0)),
                "nearest_distance": None if distance is None else round(distance, 4),
                "outcome": outcome,
            }
        )

    for candidate in candidates:
        nearest = candidate["nearest"]
        base = {
            "source_image": Path(candidate["source_image"]).name if candidate["source_image"] else None,
            "face_index": candidate["face_index"],
        }
        if nearest is None or nearest["distance"] >= threshold:
            unknown.append(
                {
                    **base,
                    "nearest_distance": None if nearest is None else round(nearest["distance"], 4),
                    "nearest_student_id": None if nearest is None else nearest["student_id"],
                    "facial_area": candidate["facial_area"],
                }
            )
            add_diagnostic(
                candidate,
                "unknown",
                None if nearest is None else nearest["distance"],
            )
            continue

        if nearest["student_id"] in used_students:
            duplicates.append({**base, "student_id": nearest["student_id"], "distance": round(nearest["distance"], 4)})
            add_diagnostic(candidate, "duplicate", nearest["distance"])
            continue

        used_students.add(nearest["student_id"])
        match = {
            "student_id": nearest["student_id"],
            "name": nearest["name"],
            "usn": nearest["usn"],
            "distance": round(nearest["distance"], 4),
            "confidence": confidence_percent(nearest["distance"], threshold),
            "source_image": base["source_image"],
            "face_index": candidate["face_index"],
        }
        if nearest["distance"] >= uncertain_cutoff:
            uncertain.append(match)
            add_diagnostic(candidate, "uncertain", nearest["distance"])
        else:
            recognized.append(match)
            add_diagnostic(candidate, "recognized", nearest["distance"])

    return {
        "recognized_students": recognized,
        "uncertain_matches": uncertain,
        "unrecognized_faces": unknown,
        "duplicate_faces": duplicates,
        "review_required": True,
        "model_name": MODEL_NAME,
        "distance_metric": "cosine",
        "threshold": threshold,
        "face_diagnostics": sorted(face_diagnostics, key=lambda item: item["face_index"]),
    }


def recognize_students(image_paths, enrolled_students):
    """Detect every face in the uploaded classroom photos and compare embeddings."""
    detected = []
    detection_counts = {
        "deepface_detections": 0,
        "zero_confidence_rejections": 0,
        "undersized_rejections": 0,
        "invalid_face_results": 0,
        "invalid_embedding_rejections": 0,
        "usable_faces": 0,
    }
    for image_path in image_paths:
        image_faces, image_counts = extract_face_embeddings_with_diagnostics(image_path)
        for key in detection_counts:
            detection_counts[key] += image_counts[key]
        for face in image_faces:
            face["source_image"] = str(image_path)
            # Keep face indexes unique across several photographs.
            face["face_index"] = len(detected)
            detected.append(face)
    result = match_detected_faces(detected, enrolled_students)
    result["face_detection_counts"] = detection_counts
    return result
