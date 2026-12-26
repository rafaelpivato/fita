"""Persistent workspace profiles. Every queued job captures its own settings."""
from django.conf import settings
from django.db import transaction

from .models import WorkspaceSettings

KINDS = ("analysis", "preview", "export")
DETECTOR_FIELDS = {"analysis_detector_max_side", "analysis_detector_fps", "analysis_landmark_fps"}
FIELDS = {f"{kind}_{key}" for kind in KINDS for key in ("width", "height", "fps")} | DETECTOR_FIELDS
PRESETS = {
    "low": {"width": 180, "height": 320, "fps": 8},
    "sd": {"width": 480, "height": 854, "fps": 15},
    "hd": {"width": 720, "height": 1280, "fps": 24},
    "full_hd": {"width": 1080, "height": 1920, "fps": 30},
}


def defaults():
    p = dict(settings.PROCESSING)
    # Preserve existing low defaults while ensuring the analysis defaults
    # remain bounded even with a custom deployment preview profile.
    import math
    w,h=p["preview_width"],p["preview_height"]
    scale=min(1,1280/max(w,h),math.sqrt(1280*720/(w*h)))
    p.update(analysis_width=max(64,int(w*scale)//2*2), analysis_height=max(64,int(h*scale)//2*2),
             analysis_fps=min(15,p["preview_fps"]))
    p.update(analysis_detector_max_side=640, analysis_detector_fps=12, analysis_landmark_fps=6)
    return p


def processing():
    row = WorkspaceSettings.objects.filter(pk=1).first()
    return {**defaults(), **(row.processing if row else {})}


def validate(values):
    from .media import MediaError
    if not isinstance(values, dict) or set(values) - FIELDS:
        raise MediaError("Unknown processing setting")
    for kind in KINDS:
        w, h, fps = (values[f"{kind}_{k}"] for k in ("width", "height", "fps"))
        limit = 1280 if kind == "analysis" else 1920
        area = 1280 * 720 if kind == "analysis" else 1920 * 1080
        if (type(w) is not int or type(h) is not int or not 64 <= min(w,h) <= max(w,h) <= limit
                or w % 2 or h % 2 or w*h > area):
            raise MediaError(f"{kind} needs even dimensions 64–{limit}, within {area} pixels")
        max_fps = 15 if kind == "analysis" else 30
        if type(fps) is not int or not 1 <= fps <= max_fps:
            raise MediaError(f"{kind} fps must be an integer from 1 to {max_fps}")
    side, fps, landmarks = (values[k] for k in ("analysis_detector_max_side", "analysis_detector_fps", "analysis_landmark_fps"))
    if (type(side) is not int or side % 2 or not 160 <= side <= 960
            or type(fps) is not int or not 4 <= fps <= 24
            or type(landmarks) is not int or not 1 <= landmarks <= fps):
        raise MediaError("Detector max side 160–960 even, FPS 4–24, landmark FPS 1–detector FPS")
    return values


@transaction.atomic
def update(values):
    from .media import MediaError
    if not isinstance(values, dict) or set(values) - FIELDS:
        raise MediaError("Unknown processing setting")
    merged = validate({**processing(), **values})
    WorkspaceSettings.objects.update_or_create(pk=1, defaults={"processing": merged})
    return merged


@transaction.atomic
def reset():
    WorkspaceSettings.objects.filter(pk=1).delete()
    return processing()
