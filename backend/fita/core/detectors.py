"""Offline bounded signal extraction. Run only in the cancellable worker subprocess.

All detector times are milliseconds on the normalized original-source clock.
Scores rank signal strength; they are not probabilities or emotion labels.
"""
import os
for key in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMBA_NUM_THREADS"):
    os.environ[key] = "1"

import json
import math
import re
from pathlib import Path
import sys
import tempfile
import time
import wave

import numpy as np

VERSION = 1
EVENT_TYPES = ("subject_motion", "camera_motion", "facial_change", "pose_change",
               "blur", "framing", "audio_peak")
HIGHLIGHT_WEIGHTS = {"subject_motion": .90, "facial_change": 1., "pose_change": .95,
                     "audio_peak": .55}


def score(value):
    return round(float(max(0., min(1., value))), 4)


class Events:
    """Merge adjacent threshold crossings; retain bounded top peaks per detector."""
    def __init__(self, duration, maximum=160):
        self.duration, self.maximum = duration, maximum
        self.active, self.events = {}, {kind: [] for kind in EVENT_TYPES}

    def add(self, kind, timestamp, strength, threshold=.45, details=None):
        strength = score(strength)
        current = self.active.get(kind)
        if current and timestamp - current["last_ms"] > 300:
            self.finish(kind)
            current = None
        if strength < threshold:
            return
        if current is None:
            self.active[kind] = {"type": kind, "first_ms": timestamp, "last_ms": timestamp,
                                 "peak_ms": timestamp, "score": strength, "signals": details or {}}
        else:
            current["last_ms"] = timestamp
            if strength > current["score"]:
                current.update(peak_ms=timestamp, score=strength, signals=details or {})

    def finish(self, kind):
        event = self.active.pop(kind, None)
        if not event:
            return
        # A long burst becomes a concise contextual highlight around its peak.
        event["start_ms"] = max(0, event["first_ms"] - 200, event["peak_ms"] - 1000)
        event["end_ms"] = min(self.duration, max(event["last_ms"] + 250, event["peak_ms"] + 250),
                              event["peak_ms"] + 1000)
        if event["end_ms"] <= event["start_ms"]:
            return
        event.pop("first_ms")
        event.pop("last_ms")
        bucket = self.events[kind]
        bucket.append(event)
        if len(bucket) > self.maximum:
            bucket.sort(key=lambda x: (-x["score"], x["peak_ms"]))
            del bucket[self.maximum:]

    def result(self):
        for kind in list(self.active):
            self.finish(kind)
        # Reserve candidates across types before filling the global budget.
        ordered = {k: sorted(v, key=lambda x: (-x["score"], x["peak_ms"])) for k, v in self.events.items()}
        output = []
        for i in range(self.maximum):
            for kind in EVENT_TYPES:
                if i < len(ordered[kind]):
                    output.append(ordered[kind][i])
                    if len(output) == self.maximum:
                        break
            if len(output) == self.maximum:
                break
        output.sort(key=lambda x: (x["peak_ms"], x["type"]))
        for index, item in enumerate(output):
            item["id"] = f"ev-{index:04d}"
        return output


def rank_highlights(events, maximum=60):
    ranked = sorted((x for x in events if x["type"] in HIGHLIGHT_WEIGHTS),
                    key=lambda x: (-x["score"] * HIGHLIGHT_WEIGHTS[x["type"]], x["peak_ms"], x["id"]))
    chosen = []
    for item in ranked:
        overlapping = next((c for c in chosen if
                            abs(c["peak_ms"] - item["peak_ms"]) <= 400 or
                            min(c["end_ms"], item["end_ms"]) - max(c["start_ms"], item["start_ms"]) >= 350), None)
        if overlapping:
            if item["type"] not in overlapping["types"]:
                overlapping["types"].append(item["type"])
                overlapping["event_ids"].append(item["id"])
            continue
        chosen.append({"id": f"hl-{len(chosen):03d}", "start_ms": item["start_ms"], "end_ms": item["end_ms"],
                       "peak_ms": item["peak_ms"], "score": score(item["score"] * HIGHLIGHT_WEIGHTS[item["type"]]),
                       "types": [item["type"]], "event_ids": [item["id"]]})
        if len(chosen) >= maximum:
            break
    return chosen


def status(state, version, **extra):
    return {"state": state, "version": version, **extra}


def motion(cv, previous, current):
    """Robust translation/affine estimate and compensated residual pixel activity."""
    h, w = current.shape
    diagonal = math.hypot(w, h)
    raw = float(np.mean(cv.absdiff(previous, current))) / 255
    if raw < .006:
        return 0., 0., False, "static"
    points = cv.goodFeaturesToTrack(previous, maxCorners=160, qualityLevel=.015, minDistance=6)
    transform = None
    if points is not None and len(points) >= 8:
        new, ok, _ = cv.calcOpticalFlowPyrLK(previous, current, points, None)
        if new is not None and ok is not None and np.count_nonzero(ok) >= 8:
            a, b = points[ok.reshape(-1) == 1], new[ok.reshape(-1) == 1]
            transform, inliers = cv.estimateAffinePartial2D(a, b, method=cv.RANSAC, ransacReprojThreshold=2.)
            if inliers is None or float(np.mean(inliers)) < .55:
                transform = None
    # A hard cut or major illumination jump should not become a motion highlight.
    if transform is None:
        if raw > .25:
            return 0., 0., True, "discontinuity"
        # Low-texture footage: no trustworthy camera estimate. Use conservative
        # mean-centered frame difference, not a claim of subject motion certainty.
        delta = current.astype(np.float32) - previous.astype(np.float32)
        residual = float(np.mean(np.abs(delta - np.median(delta)))) / 255
        return score(residual / .10), 0., False, "uncompensated"
    shift = math.hypot(float(transform[0, 2]), float(transform[1, 2]))
    rotation_scale = math.hypot(float(transform[0, 0] - 1), float(transform[0, 1]))
    global_score = score((shift / diagonal + rotation_scale * .4) / .035)
    warped = cv.warpAffine(previous, transform, (w, h), flags=cv.INTER_LINEAR)
    mask = cv.warpAffine(np.ones_like(previous), transform, (w, h), flags=cv.INTER_NEAREST) > 0
    delta = current.astype(np.float32)[mask] - warped.astype(np.float32)[mask]
    if not len(delta):
        return 0., global_score, False, "insufficient_overlap"
    delta = np.abs(delta - np.median(delta))
    changed = float(np.mean(delta > 18))
    residual_score = score(changed / .22)
    return residual_score, global_score, False, "compensated"


def make_landmarker(kind, model_root):
    from .model_assets import checked_model
    name = "face_landmarker.task" if kind == "face" else "pose_landmarker_lite.task"
    model = checked_model(model_root, name)
    if model is None:
        return None, status("unavailable", "mediapipe", detail="model_missing_or_checksum_mismatch")
    try:
        import mediapipe as mp
        from mediapipe.tasks.python import vision, BaseOptions
        if kind == "face":
            instance = vision.FaceLandmarker.create_from_options(vision.FaceLandmarkerOptions(
                base_options=BaseOptions(model_asset_path=str(model)), running_mode=vision.RunningMode.VIDEO,
                num_faces=1, output_face_blendshapes=True))
        else:
            instance = vision.PoseLandmarker.create_from_options(vision.PoseLandmarkerOptions(
                base_options=BaseOptions(model_asset_path=str(model)), running_mode=vision.RunningMode.VIDEO,
                num_poses=1))
        return (instance, mp), status("completed", mp.__version__, model=name, samples=0, detections=0)
    except Exception as exc:
        # Native loaders often fail because a system shared library is missing.
        # Expose its bounded basename, never an arbitrary path or exception text.
        missing = re.search(r"\b(lib[A-Za-z0-9_.+-]+\.so(?:\.[0-9]+)*): cannot open shared object file", str(exc)) if isinstance(exc, OSError) else None
        detail = f"missing_library:{missing.group(1)}" if missing else type(exc).__name__
        return None, status("unavailable", "mediapipe", detail=detail)


def verify_models(model_root):
    """Fail the container build if native dependencies or CPU models cannot load."""
    for kind in ("face", "pose"):
        instance, diagnostic = make_landmarker(kind, model_root)
        if instance is None:
            raise RuntimeError(f"{kind} model initialization failed: {diagnostic['detail']}")
        landmark, mp = instance
        try:
            landmark.detect_for_video(mp.Image(image_format=mp.ImageFormat.SRGB, data=np.zeros((64, 64, 3), dtype=np.uint8)), 0)
        finally:
            landmark.close()


def face_vector(result):
    if not result.face_landmarks or not result.face_blendshapes:
        return None
    vector = {}
    for item in result.face_blendshapes[0]:
        name = item.category_name
        if not name:
            continue
        # Ordinary speech commonly moves lips/jaw; emphasize other changes.
        weight = .35 if name.startswith(("mouth", "jaw")) else 1.
        vector[name] = float(item.score) * weight
    points = result.face_landmarks[0]
    xs, ys = [p.x for p in points], [p.y for p in points]
    x, y = (min(xs) + max(xs))/2, (min(ys)+max(ys))/2
    return vector, (x, y, max(xs)-min(xs), max(ys)-min(ys))


def pose_vector(result):
    if not result.pose_landmarks:
        return None
    p = result.pose_landmarks[0]
    # Normalize visible joints relative to torso and shoulder width.
    good = np.array([float(x.visibility or 0) >= .5 for x in p])
    if not all(good[i] for i in (11, 12, 23, 24)):
        return None
    xy = np.array([(x.x, x.y) for x in p], dtype=np.float32)
    center = (xy[23] + xy[24]) / 2
    scale = max(.05, float(np.linalg.norm(xy[11] - xy[12])),
                float(np.linalg.norm((xy[11]+xy[12])/2-center)))
    return (xy-center)/scale, good


def visual(path, duration, fps, landmark_fps, model_root, collector):
    diagnostics = {}
    try:
        import cv2 as cv
        cv.setNumThreads(1)
        cv.setRNGSeed(7)
        source = cv.VideoCapture(str(path))
        if not source.isOpened():
            raise ValueError("Cannot decode detector proxy")
    except Exception as exc:
        return {kind: status("unavailable", "opencv", detail=type(exc).__name__) for kind in
                ("motion", "quality", "face", "pose")}
    diagnostics.update(motion=status("completed", cv.__version__, samples=0),
                       quality=status("completed", cv.__version__, samples=0))
    face, diagnostics["face"] = make_landmarker("face", model_root)
    pose, diagnostics["pose"] = make_landmarker("pose", model_root)
    prior_gray = prior_face = prior_pose = None
    index, last_landmark = 0, -10000
    try:
        while True:
            ok, image = source.read()
            if not ok:
                break
            timestamp = round(index * 1000 / fps)
            index += 1
            if timestamp >= duration:
                break
            gray = cv.cvtColor(image, cv.COLOR_BGR2GRAY)
            diagnostics["quality"]["samples"] += 1
            lap = float(cv.Laplacian(gray, cv.CV_64F).var())
            # Sharpness is image-dependent, not an objective quality judgment.
            collector.add("blur", timestamp, score((35-lap)/35), .5,
                          {"laplacian_variance": round(lap, 2)})
            if prior_gray is not None:
                s, c, cut, method = motion(cv, prior_gray, gray)
                diagnostics["motion"]["samples"] += 1
                if cut:
                    prior_face = prior_pose = None
                else:
                    collector.add("subject_motion", timestamp, s, .45, {"method": method, "camera_score": c})
                    collector.add("camera_motion", timestamp, c, .40, {"method": method})
            prior_gray = gray
            if timestamp - last_landmark < 1000 / landmark_fps - 1:
                continue
            last_landmark = timestamp
            if face or pose:
                rgb = cv.cvtColor(image, cv.COLOR_BGR2RGB)
            if face:
                try:
                    instance, mp = face
                    diagnostics["face"]["samples"] += 1
                    v = face_vector(instance.detect_for_video(mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb), timestamp))
                    if v is not None:
                        diagnostics["face"]["detections"] += 1
                        vec, (x,y,w,h) = v
                        framing = score(max(abs(x-.5), abs(y-.5)) / .4)
                        collector.add("framing", timestamp, framing, .55,
                                      {"center_x": round(x,4),"center_y": round(y,4),"width":round(w,4),"height":round(h,4)})
                        if prior_face is not None and math.hypot(x-prior_face[1][0],y-prior_face[1][1]) < .2:
                            changes = sorted((abs(val-prior_face[0].get(key, val)) for key,val in vec.items()),reverse=True)
                            delta = sum(changes[:5])/max(1,min(5,len(changes)))
                            collector.add("facial_change",timestamp,score(delta/.22),.42,{"expression_delta":round(delta,4)})
                    prior_face = v
                except Exception as exc:
                    diagnostics["face"]["state"] = "failed"
                    diagnostics["face"]["detail"] = type(exc).__name__
                    face[0].close()
                    face = None
            if pose:
                try:
                    instance, mp = pose
                    diagnostics["pose"]["samples"] += 1
                    v = pose_vector(instance.detect_for_video(mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb), timestamp))
                    if v is not None:
                        diagnostics["pose"]["detections"] += 1
                        if prior_pose is not None:
                            joints = v[1] & prior_pose[1]
                            if np.count_nonzero(joints) >= 6:
                                change = float(np.percentile(np.linalg.norm(v[0][joints]-prior_pose[0][joints],axis=1),80))
                                collector.add("pose_change",timestamp,score(change/.45),.42,{"joint_delta":round(change,4)})
                    prior_pose = v
                except Exception as exc:
                    diagnostics["pose"]["state"] = "failed"
                    diagnostics["pose"]["detail"] = type(exc).__name__
                    pose[0].close()
                    pose = None
    finally:
        source.release()
        for item in (face,pose):
            if item:
                item[0].close()
    return diagnostics


def source_audio(path, duration, collector):
    if not path:
        return status("skipped", "rms-1", detail="no_audio")
    # Streaming 50-ms windows and adaptive baseline. Avoid massive waveform arrays.
    from collections import deque
    history = deque(maxlen=40)
    count = 0
    with wave.open(str(path),"rb") as f:
        rate = f.getframerate()
        size = max(1, rate//20)
        if f.getnchannels()!=1 or f.getsampwidth()!=2:
            return status("failed","rms-1",detail="unsupported_pcm")
        while True:
            data = f.readframes(size)
            if not data:
                break
            a = np.frombuffer(data,dtype="<i2").astype(np.float32) / 32768
            rms = float(np.sqrt(np.mean(a*a)))
            baseline = max(.012, float(np.median(history)) if history else .012)
            timestamp = min(duration-1,round(count*size*1000/rate))
            if rms >= .035:
                collector.add("audio_peak",timestamp,score((rms/baseline-1)/5),.40,
                              {"rms_dbfs":round(20*math.log10(max(rms,1e-8)),2)})
            history.append(rms)
            count += 1
    return status("completed","rms-1",samples=count)


def analyze_video(proxy, audio, duration, profile, model_root):
    start = time.monotonic()
    events = Events(duration, profile["max_events"])
    detectors = visual(proxy,duration,profile["fps"],profile["landmark_fps"],model_root,events)
    try:
        detectors["audio"] = source_audio(audio,duration,events)
    except Exception as exc:
        detectors["audio"] = status("failed","rms-1",detail=type(exc).__name__)
    result = events.result()
    return {"version":VERSION, "detectors":detectors, "events":result,
            "highlights":rank_highlights(result), "elapsed_ms":round((time.monotonic()-start)*1000)}


def configure_music_cache(root):
    """Numba must never try writing into root-owned site-packages or HOME."""
    root = Path(root)
    for variable, name in (("NUMBA_CACHE_DIR", "numba"), ("MPLCONFIGDIR", "matplotlib")):
        folder = root / name
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.environ[variable] = str(folder)


def verify_music():
    """Exercise non-silent onset/beat inference inside the unprivileged image."""
    with tempfile.TemporaryDirectory(prefix="fita-music-check-") as tmp:
        configure_music_cache(Path(tmp) / "cache")
        sample_rate = 22050
        duration = 8000
        # Diagnostic impulses (not a musical recording) at 500 ms intervals.
        samples = np.zeros(sample_rate * 8, dtype="<i2")
        rng = np.random.default_rng(17)
        for i in range(1, 16):
            begin = round(i * .5 * sample_rate)
            samples[begin:begin+250] = rng.integers(-24000, 24000, 250, dtype=np.int16)
        path = Path(tmp) / "pulses.wav"
        with wave.open(str(path), "wb") as file:
            file.setparams((1, 2, sample_rate, 0, "NONE", "not compressed"))
            file.writeframes(samples.tobytes())
        result = analyze_music(path, duration)
        if result["tempo_status"] != "estimated" or not 115 <= result["tempo_bpm"] <= 125 or len(result["beats_ms"]) < 10:
            raise RuntimeError("Music beat verification failed")
        print(f"Verified diagnostic pulse tempo: {result['tempo_bpm']} BPM")


def analyze_music(path, duration):
    """Local onset/tempo estimation, no file downloads. Input is authorized decoded PCM."""
    import librosa
    from importlib.metadata import version
    with wave.open(str(path),"rb") as f:
        rate = f.getframerate()
        y = np.frombuffer(f.readframes(f.getnframes()),dtype="<i2").astype(np.float32)/32768
    info = {"version":VERSION,"detector":status("completed",version("librosa")), "tempo_bpm":None,
            "tempo_status":"uncertain","beats_ms":[],"onsets_ms":[]}
    if len(y) < rate or float(np.max(np.abs(y))) < .005:
        info["tempo_status"]="insufficient_signal"
        return info
    hop=256
    onset=librosa.onset.onset_strength(y=y,sr=rate,hop_length=hop)
    peaks=librosa.onset.onset_detect(onset_envelope=onset,sr=rate,hop_length=hop)
    bpm, beats=librosa.beat.beat_track(onset_envelope=onset,sr=rate,hop_length=hop,trim=True)
    def times(frames):
        return sorted({min(duration-1,round(float(t)*1000)) for t in
                       librosa.frames_to_time(frames,sr=rate,hop_length=hop) if 0<=t*1000<duration})[:10000]
    info["onsets_ms"], info["beats_ms"] = times(peaks),times(beats)
    bpm=float(np.asarray(bpm).reshape(-1)[0])
    if len(info["beats_ms"])>=4 and math.isfinite(bpm) and bpm>0:
        deviations=np.diff(info["beats_ms"])
        if float(np.std(deviations))/max(1,float(np.mean(deviations))) < .25:
            info.update(tempo_bpm=round(bpm,2),tempo_status="estimated")
    return info


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "verify":
        verify_models(sys.argv[2])
        sys.exit(0)
    if len(sys.argv) == 2 and sys.argv[1] == "verify-music":
        verify_music()
        sys.exit(0)
    mode, request, output = sys.argv[1:4]
    p = json.loads(Path(request).read_text(encoding="utf-8"))
    if mode == "video":
        result = analyze_video(p["proxy"], p.get("audio"), p["duration_ms"], p["profile"], p["model_root"])
    elif mode == "music":
        configure_music_cache(p["cache_dir"])
        result = analyze_music(p["audio"], p["duration_ms"])
    else:
        raise ValueError("Unknown detector mode")
    Path(output).write_text(json.dumps(result,allow_nan=False),encoding="utf-8")
