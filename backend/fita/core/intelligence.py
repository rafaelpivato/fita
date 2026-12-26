"""Bounded local evidence queries and detector subprocess orchestration."""
import json
import logging
import math
import subprocess
import sys

from django.conf import settings
from . import configuration, execution, media
from .model_assets import MODELS
from .models import AssetAnalysis, Job, Project

logger = logging.getLogger(__name__)
VERSION = 1
TYPES = ("subject_motion", "camera_motion", "facial_change", "pose_change", "blur", "framing", "audio_peak")


def profile():
    p = configuration.processing()
    return {"version": VERSION, "max_side": p["analysis_detector_max_side"],
            "fps": p["analysis_detector_fps"], "landmark_fps": p["analysis_landmark_fps"],
            "max_events": settings.DETECTOR_MAX_EVENTS, "timeout": settings.DETECTOR_TIMEOUT,
            "models": {key: item[-1] for key, item in MODELS.items()}}


def subprocess_result(mode, staging, request, timeout, progress):
    from .analysis import AnalysisError
    request_file, result_file = staging/"detector-request.json", staging/"detector-result.json"
    try:
        request_file.write_text(json.dumps(request), encoding="utf-8")
        execution.run([sys.executable, "-m", "fita.core.detectors", mode, str(request_file), str(result_file)],
                      check=True, timeout=timeout, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                      progress=progress)
        result = json.loads(result_file.read_text(encoding="utf-8"))
        if result.get("version") != VERSION:
            raise ValueError("Detector result version mismatch")
        return result
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        detail = type(exc).__name__
        if isinstance(exc, subprocess.CalledProcessError):
            stderr = (exc.stderr or b"").decode(errors="replace")[-16000:]
            if "cannot cache function" in stderr or "no locator available" in stderr:
                detail = "Numba cache unavailable"
            elif "PermissionError:" in stderr:
                detail = "Permission denied"
            elif "ModuleNotFoundError:" in stderr:
                detail = "Missing Python dependency"
            else:
                # Report the exception class only, not private media paths.
                import re
                failures = re.findall(r"^([A-Za-z_][A-Za-z0-9_]*(?:Error|Exception)):", stderr, re.MULTILINE)
                detail = failures[-1] if failures else f"Process exit {exc.returncode}"
        logger.warning("Local %s detector failed: %s", mode, detail)
        raise AnalysisError(f"Local {mode} detector failed: {detail}") from None
    finally:
        request_file.unlink(missing_ok=True)
        result_file.unlink(missing_ok=True)


def run_video(row, original, audio, staging):
    from .analysis import run_ffmpeg, AnalysisError
    p = row.profile["intelligence"]
    source = row.source
    # Reuses of identical bytes can reuse numerical evidence for exactly the
    # same detector profile. Explicit reanalysis of a source remains fresh.
    if row.number == 1:
        for old in AssetAnalysis.objects.filter(source__sha256=source.sha256, job__state=Job.State.SUCCEEDED).exclude(
                source_id=source.id).order_by("-created_at")[:20]:
            data = old.result.get("intelligence", {})
            if old.profile.get("intelligence") == p and data.get("detectors") and all(
                    d["state"] in ("completed", "skipped") for d in data["detectors"].values()):
                data = json.loads(json.dumps(data))
                for item in data.get("events", []) + data.get("highlights", []):
                    item.pop("frame_indices", None)
                data["cache_hit"] = True
                return data
    proxy = staging/"detector-proxy.mp4"
    size, fps = p["max_side"], p["fps"]
    duration = source.duration_ms/1000
    try:
        run_ffmpeg([*media.INPUT_OPTIONS, "-i", str(original), "-map", "0:V:0", "-an",
                    "-vf", f"fps={fps},scale={size}:{size}:force_original_aspect_ratio=decrease:force_divisible_by=2,setsar=1",
                    "-t", str(duration), "-c:v", "libx264", "-preset", "ultrafast", "-threads", "1",
                    "-pix_fmt", "yuv420p", str(proxy)], p["timeout"], ("detector_proxy",72,78,duration))
        return subprocess_result("video", staging, {"proxy":str(proxy), "audio":str(audio) if audio else None,
            "duration_ms":source.duration_ms, "profile":p, "model_root":str(settings.VISION_MODELS_DIR)},
            p["timeout"], ("detecting_signals",78,92,None))
    except (AnalysisError, OSError, subprocess.SubprocessError) as exc:
        return {"version":VERSION, "detectors":{kind:{"state":"failed","detail":type(exc).__name__}
                for kind in ("motion","quality","face","pose","audio")}, "events":[], "highlights":[]}
    finally:
        proxy.unlink(missing_ok=True)


def enrich_frames(data, frames):
    # A reference is the nearest available preview sample, not an assertion
    # that the preview frame occurred at precisely the detector timestamp.
    for event in data.get("events", []) + data.get("highlights", []):
        event["frame_indices"] = sorted({min(frames, key=lambda f: abs(f["timestamp_ms"]-ms))["index"]
            for ms in (event["start_ms"], event["peak_ms"], event["end_ms"]-1)})


def summarize(data):
    if not data:
        return None
    return {"version":data["version"],"detectors":data.get("detectors",{}),
            "event_count":len(data.get("events",[])), "highlight_count":len(data.get("highlights",[])),
            "elapsed_ms":data.get("elapsed_ms"), "cache_hit":data.get("cache_hit",False)}


def page(analysis_id, types=None, start_ms=None, end_ms=None, min_score=0., order="score", offset=0, limit=50):
    from .analysis import successful, AnalysisError
    row = successful(analysis_id)
    if (types is not None and (not isinstance(types,list) or len(types)>len(TYPES) or any(t not in TYPES for t in types))
            or type(offset) is not int or not 0<=offset<=10000 or type(limit) is not int or not 1<=limit<=100
            or type(min_score) not in (int,float) or not 0<=min_score<=1 or order not in ("score","time")):
        raise AnalysisError("Invalid event filters or pagination")
    start = 0 if start_ms is None else start_ms
    end = row.source.duration_ms if end_ms is None else end_ms
    if type(start) is not int or type(end) is not int or not 0<=start<end<=row.source.duration_ms:
        raise AnalysisError("Use a nonempty interval within the source")
    data = row.result.get("intelligence",{})
    events = [e for e in data.get("events",[]) if (types is None or e["type"] in types)
              and e["start_ms"]<end and e["end_ms"]>start and e["score"]>=min_score]
    events.sort(key=lambda e:(-e["score"],e["peak_ms"],e["id"]) if order=="score" else (e["peak_ms"],e["id"]))
    return {"analysis_id":str(row.id),"source_id":str(row.source_id),"intelligence":summarize(data),
            "status":"available" if data else "reanalysis_required", "total":len(events),"offset":offset,
            "next_offset":offset+limit if offset+limit<len(events) else None,"events":events[offset:offset+limit]}


def project_highlights(project_id, source_ids=None, limit=50):
    from .analysis import AnalysisError
    project = media._get(Project, project_id)
    if type(limit) is not int or not 1<=limit<=100:
        raise AnalysisError("Limit must be 1–100")
    sources = project.sources.order_by("created_at","id")
    if source_ids is not None:
        if not isinstance(source_ids,list) or not 1<=len(source_ids)<=100:
            raise AnalysisError("Select 1–100 source IDs")
        ids = {media._uuid(i) for i in source_ids}
        sources = sources.filter(pk__in=ids)
        if sources.count()!=len(ids):
            raise AnalysisError("Every source must belong to the project")
    total_sources = sources.count()
    candidates, coverage = [], []
    for source in sources[:100]:
        row = source.analyses.filter(job__state=Job.State.SUCCEEDED,profile__intelligence__version=VERSION).order_by("-number").first()
        data = row.result.get("intelligence",{}) if row else {}
        highlights = data.get("highlights",[])
        coverage.append({"source_id":str(source.id),"analysis_id":str(row.id) if row else None,
                         "status":"available" if data else "reanalysis_required",
                         "highlight_count":len(highlights),"duration_ms":source.duration_ms,
                         "detectors":data.get("detectors",{})})
        candidates.extend({**h,"source_id":str(source.id),"analysis_id":str(row.id),"source_name":source.name,
                           "duration_ms":source.duration_ms} for h in highlights)
    candidates.sort(key=lambda x:(-x["score"],x["source_id"],x["peak_ms"]))
    return {"project_id":str(project.id),"coverage":coverage,"sources_truncated":total_sources>100,
            "total":len(candidates),"highlights":candidates[:limit]}


def suggest(project_id, source_ids=None, target_ms=10000, clip_ms=1000, music_id=None):
    from .analysis import AnalysisError
    from .music_analysis import latest_success
    if type(target_ms) is not int or not 500<=target_ms<=settings.MAX_COMPOSITION_MS or type(clip_ms) is not int or not 500<=clip_ms<=3000:
        raise AnalysisError("Target must be 500–120000 ms and clip length 500–3000 ms")
    data = project_highlights(project_id,source_ids,100)
    candidates = data["highlights"]
    minimum = max(500, math.ceil(1000/configuration.processing()["preview_fps"]))
    clip_ms = max(clip_ms,minimum)
    beats, music_row = [], None
    if music_id is not None:
        from .models import MusicAsset
        music_asset = media._get(MusicAsset,music_id)
        music_row = latest_success(music_asset)
        if music_row and music_row.result.get("tempo_status")=="estimated":
            beats = music_row.result["beats_ms"]
    segments, evidence, used = [], [], {}
    cursor = 0
    # Prefer a different original for the next cut when candidates permit.
    while candidates and len(segments)<settings.MAX_SEGMENTS and target_ms-cursor>=minimum:
        previous = segments[-1]["source_id"] if segments else None
        index = next((i for i,c in enumerate(candidates) if c["source_id"]!=previous),0)
        c = candidates.pop(index)
        length = min(clip_ms,target_ms-cursor,c["duration_ms"])
        # Snap cut end to a nearby estimated beat, but only within coverage.
        nearby = [b-cursor for b in beats if minimum<=b-cursor<=min(3000,target_ms-cursor,c["duration_ms"])
                  and abs(b-cursor-length)<=250]
        if nearby:
            length = min(nearby,key=lambda x:abs(x-length))
        if length<minimum:
            continue
        start = max(0,min(c["duration_ms"]-length,c["peak_ms"]-length//2))
        end = start+length
        spans = used.setdefault(c["source_id"],[])
        if any(min(end,b)>max(start,a) for a,b in spans):
            continue
        spans.append((start,end))
        segments.append({"source_id":c["source_id"],"analysis_id":c["analysis_id"],"start_ms":start,"end_ms":end})
        evidence.append({"highlight_id":c["id"],"score":c["score"],"types":c["types"],"output_end_ms":cursor+length,
                         "beat_aligned":cursor+length in beats,"frame_indices":c.get("frame_indices",[])})
        cursor += length
    return {"project_id":str(project_id),"segments":segments,"evidence":evidence,"duration_ms":cursor,
            "target_ms":target_ms,"status":"complete" if cursor>=target_ms-minimum+1 else "insufficient_candidates",
            "beat_alignment":"estimated" if beats else "unavailable" if music_id else "not_requested",
            "music_analysis_id":str(music_row.id) if music_row else None,"coverage":data["coverage"],
            "note":"Read-only candidate recipe; no edit created. Scores are heuristic, not semantic labels."}
