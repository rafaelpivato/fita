"""Explicit, build-time provisioning of fixed, publicly documented MediaPipe models."""
import hashlib
import os
from pathlib import Path
import sys
import urllib.request

MODELS = {
    "face_landmarker.task": (
        "https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task",
        "64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff"),
    "pose_landmarker_lite.task": (
        "https://storage.googleapis.com/mediapipe-models/pose_landmarker/pose_landmarker_lite/float16/1/pose_landmarker_lite.task",
        "59929e1d1ee95287735ddd833b19cf4ac46d29bc7afddbbf6753c459690d574a"),
}


def checked_model(root, name):
    file = Path(root) / name
    if not file.is_file() or file.stat().st_size > 32 * 1024 * 1024:
        return None
    with file.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    return file if digest == MODELS[name][1] else None


def provision(root):
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    for name, (url, expected) in MODELS.items():
        if checked_model(root, name):
            continue
        target = root / name
        tmp = root / (name + ".tmp")
        try:
            with urllib.request.urlopen(url, timeout=60) as response, tmp.open("wb") as stream:
                content = response.read(32 * 1024 * 1024 + 1)
                if len(content) > 32 * 1024 * 1024 or hashlib.sha256(content).hexdigest() != expected:
                    raise ValueError("Model asset checksum/size mismatch: " + name)
                stream.write(content)
            tmp.replace(target)
        finally:
            tmp.unlink(missing_ok=True)


if __name__ == "__main__":
    provision(sys.argv[1] if len(sys.argv) == 2 else os.environ.get("FITA_VISION_MODELS_DIR", "/opt/fita/models"))
