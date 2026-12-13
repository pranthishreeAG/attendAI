"""Turn one student photograph into a numerical face embedding.

An embedding is a list of numbers that describes a face. The program compares
those numbers later. It does not identify anyone from the file name.
"""

import math
import numbers

import numpy as np

# Facenet is the recognition model used everywhere in this project.
# DeepFace publishes a cosine distance threshold of 0.40 for Facenet:
# a smaller distance means the two faces are more alike.
MODEL_NAME = "Facenet"
DETECTOR_BACKEND = "opencv"
DISTANCE_METRIC = "cosine"
EMBEDDING_DIMENSION = 128
# Official DeepFace verification threshold for Facenet + cosine distance.
RECOGNITION_THRESHOLD = 0.40
# Matches closer than this fraction of the threshold are accepted automatically.
# Matches between this cutoff and the threshold are shown as uncertain.
UNCERTAIN_RATIO = 0.75


class FaceProcessingError(Exception):
    """A photo could not be converted into a reliable face embedding."""


def validate_embedding(values):
    """Return a FaceNet vector as floats after validating its shape and values."""
    message = (
        "The recognition model returned an invalid feature vector; "
        "expected 128 finite numeric values."
    )
    if isinstance(values, np.ndarray):
        if values.ndim != 1:
            raise FaceProcessingError(message)
    elif not isinstance(values, (list, tuple)):
        raise FaceProcessingError(message)

    if len(values) != EMBEDDING_DIMENSION:
        raise FaceProcessingError(message)

    vector = []
    for value in values:
        if isinstance(value, (bool, np.bool_)) or not isinstance(value, numbers.Real):
            raise FaceProcessingError(message)
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError) as exc:
            raise FaceProcessingError(message) from exc
        if not math.isfinite(number):
            raise FaceProcessingError(message)
        vector.append(number)
    return vector


def _load_deepface():
    try:
        from deepface import DeepFace
    except ImportError as exc:
        raise FaceProcessingError(
            "DeepFace is not installed. Run pip install -r requirements.txt and try again."
        ) from exc
    return DeepFace


def _represent(image_path):
    DeepFace = _load_deepface()
    try:
        faces = DeepFace.represent(
            img_path=image_path,
            model_name=MODEL_NAME,
            detector_backend=DETECTOR_BACKEND,
            enforce_detection=False,
            align=True,
        )
    except Exception as exc:
        raise FaceProcessingError(
            "The photo could not be processed. Use a clear JPG, PNG or WEBP image."
        ) from exc

    diagnostics = {
        "deepface_detections": 0,
        "zero_confidence_rejections": 0,
        "undersized_rejections": 0,
        "invalid_face_results": 0,
        "invalid_embedding_rejections": 0,
        "usable_faces": 0,
    }
    if not isinstance(faces, list):
        return [], diagnostics
    diagnostics["deepface_detections"] = len(faces)

    detected = []
    for face in faces:
        if not isinstance(face, dict) or not face.get("embedding"):
            diagnostics["invalid_face_results"] += 1
            continue
        # DeepFace can return the whole photo with confidence 0 when it finds no face.
        # That result is not a real detection, so it must not be compared.
        if "face_confidence" in face and float(face["face_confidence"]) <= 0:
            diagnostics["zero_confidence_rejections"] += 1
            continue
        area = face.get("facial_area") or {}
        if int(area.get("w", 0)) < 20 or int(area.get("h", 0)) < 20:
            diagnostics["undersized_rejections"] += 1
            continue
        detected.append(face)
    return detected, diagnostics


def generate_embedding(image_path):
    """Create one embedding from a registration photo that contains one face."""
    faces, _ = _represent(image_path)
    if len(faces) == 0:
        raise FaceProcessingError(
            "No face was detected. Upload a clear photo of one student looking at the camera."
        )
    if len(faces) > 1:
        raise FaceProcessingError(
            "More than one face was detected. Registration needs a photo of only that student."
        )
    return validate_embedding(faces[0]["embedding"])


def extract_face_embeddings(image_path):
    """Create one embedding for every face found in a classroom photograph."""
    extracted, _ = extract_face_embeddings_with_diagnostics(image_path)
    return extracted


def extract_face_embeddings_with_diagnostics(image_path):
    """Create attendance embeddings and non-biometric detection diagnostics."""
    faces, diagnostics = _represent(image_path)
    extracted = []
    for index, face in enumerate(faces):
        try:
            vector = validate_embedding(face["embedding"])
        except FaceProcessingError:
            diagnostics["invalid_embedding_rejections"] += 1
            continue
        area = face.get("facial_area") or {}
        extracted.append(
            {
                "face_index": index,
                "embedding": vector,
                "facial_area": {
                    "x": int(area.get("x", 0)),
                    "y": int(area.get("y", 0)),
                    "w": int(area.get("w", 0)),
                    "h": int(area.get("h", 0)),
                },
            }
        )
    diagnostics["usable_faces"] = len(extracted)
    return extracted, diagnostics


def cosine_distance(left, right):
    """Return cosine distance. 0 means the same direction; larger means less similar."""
    left_vector = np.asarray(left, dtype=np.float64)
    right_vector = np.asarray(right, dtype=np.float64)
    if left_vector.shape != right_vector.shape or left_vector.size == 0:
        return 1.0
    left_norm = np.linalg.norm(left_vector)
    right_norm = np.linalg.norm(right_vector)
    if left_norm == 0 or right_norm == 0:
        return 1.0
    similarity = float(np.dot(left_vector, right_vector) / (left_norm * right_norm))
    similarity = max(-1.0, min(1.0, similarity))
    return 1.0 - similarity


def confidence_percent(distance, threshold=RECOGNITION_THRESHOLD):
    """Map a distance below the threshold onto a 0-100 score."""
    if threshold <= 0 or distance >= threshold:
        return 0.0
    score = (1.0 - (distance / threshold)) * 100.0
    return round(max(0.0, min(100.0, score)), 1)
