"""M8 local audio evidence and versioned, non-destructive treatment plans.

Measurements use decoded 16 kHz mono PCM; level estimates are RMS/peak dBFS,
not LUFS or true peak. Speech timestamps come from local Whisper/VAD results.
"""
import math
import wave

import numpy as np

VERSION = 1
LEVELS = {"off": 0, "light": 6, "medium": 12, "strong": 20}
DEFAULT = {"denoise": "auto", "normalize": True, "compress": False}
DEFAULT_DUCKING = {"enabled": True, "depth_db": 12.0, "attack_ms": 150, "release_ms": 350}


def db(amplitude):
    return round(20 * math.log10(max(1e-8, float(amplitude))), 2)


def merge(intervals, gap=0):
    result = []
    for a, b in sorted(intervals):
        if b <= a:
            continue
        if result and a <= result[-1][1] + gap:
            result[-1][1] = max(result[-1][1], b)
        else:
            result.append([a, b])
    return result


def measure(path, transcript, duration_ms):
    """Streaming bounded analysis; retain intervals, not PCM or full waveform."""
    if not path:
        return {"version": VERSION, "state": "no_audio", "speech_intervals": []}
    speech = merge([(max(0, s["start_ms"]), min(duration_ms, s["end_ms"]))
                    for s in transcript.get("segments", [])]) if transcript.get("status") == "completed" else []
    peak = energy = speech_energy = 0.0
    samples = speech_samples = 0
    quiet = []
    cursor = 0
    with wave.open(str(path), "rb") as stream:
        rate = stream.getframerate()
        if stream.getnchannels() != 1 or stream.getsampwidth() != 2:
            return {"version": VERSION, "state": "unavailable", "detail": "unsupported_pcm", "speech_intervals": []}
        step = max(1, rate // 10)
        while data := stream.readframes(step):
            a = samples * 1000 // rate
            y = np.frombuffer(data, dtype="<i2").astype(np.float64) / 32768
            e = float(np.dot(y, y))
            samples += len(y)
            b = samples * 1000 // rate
            peak = max(peak, float(np.max(np.abs(y))))
            energy += e
            while cursor < len(speech) and speech[cursor][1] <= a:
                cursor += 1
            overlap = cursor < len(speech) and speech[cursor][0] < b
            # Use only windows fully within a speech interval for gain estimates.
            if overlap and speech[cursor][0] <= a and b <= speech[cursor][1]:
                speech_energy += e
                speech_samples += len(y)
            elif not overlap and speech:
                quiet.append(db(math.sqrt(e / len(y))))
            if samples % (step * 200) == 0:
                from .execution import checkpoint
                checkpoint("measuring_audio")
    noise_floor = None
    # A conservative stationary-noise proxy: enough non-speech windows and
    # stable levels. No claim that a loud non-speech sound is unwanted noise.
    if len(quiet) >= 5:
        low, med, high = np.percentile(quiet, [10,50,90])
        if high-low <= 9 and -80 <= med <= -20:
            noise_floor = round(float(med), 2)
    return {"version": VERSION, "state": "completed", "method": "pcm_mono_rms_v1",
            "rms_dbfs": db(math.sqrt(energy / samples)) if samples else None,
            "peak_dbfs": db(peak) if samples else None,
            "speech_rms_dbfs": db(math.sqrt(speech_energy / speech_samples)) if speech_samples else None,
            "noise_floor_dbfs": noise_floor, "noise_windows": len(quiet),
            "speech_state": "estimated" if speech else ("none_detected" if transcript.get("status") in ("completed", "silent_audio") else "unavailable"),
            "speech_intervals": speech}


def summary(evidence):
    if not evidence:
        return {"state": "reanalysis_required"}
    return {**{k: v for k, v in evidence.items() if k != "speech_intervals"},
            "speech_interval_count": len(evidence.get("speech_intervals", []))}


def inspect(analysis_id, offset=0, limit=100):
    from .analysis import successful, AnalysisError
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 100:
        raise AnalysisError("Use offset >= 0 and limit 1–100")
    row = successful(analysis_id)
    evidence = row.result.get("audio_quality")
    intervals = (evidence or {}).get("speech_intervals", [])
    return {"analysis_id": str(row.id), "source_id": str(row.source_id),
            **summary(evidence), "speech_intervals": intervals[offset:offset+limit],
            "next_offset": offset+limit if offset+limit < len(intervals) else None}


def validate_treatment(value, partial=False):
    from .media import MediaError
    if not isinstance(value, dict) or set(value) - set(DEFAULT):
        raise MediaError("Treatment accepts denoise, normalize and compress")
    result = {} if partial else dict(DEFAULT)
    if "denoise" in value:
        if value["denoise"] not in ("auto", *LEVELS) or not isinstance(value["denoise"], str):
            raise MediaError("Denoise must be auto, off, light, medium or strong")
        result["denoise"] = value["denoise"]
    for key in ("normalize", "compress"):
        if key in value:
            if type(value[key]) is not bool:
                raise MediaError(f"{key} must be boolean")
            result[key] = value[key]
    return result


def validate_ducking(value):
    from .media import MediaError
    if not isinstance(value, dict) or set(value) - set(DEFAULT_DUCKING):
        raise MediaError("Ducking accepts enabled, depth_db, attack_ms, release_ms")
    result = {**DEFAULT_DUCKING, **value}
    if type(result["enabled"]) is not bool or type(result["depth_db"]) not in (int,float) or not 0 <= result["depth_db"] <= 30:
        raise MediaError("Ducking requires boolean enabled and depth 0–30 dB")
    for key in ("attack_ms","release_ms"):
        if type(result[key]) is not int or not 10 <= result[key] <= 3000:
            raise MediaError("Ducking attack/release must be 10–3000 milliseconds")
    return result


def evidence_for(segment, source):
    from .models import Job
    # Respect an explicitly selected analysis if it contains M8 evidence;
    # otherwise use the latest completed M8 analysis, if available.
    rows = source.analyses.filter(job__state=Job.State.SUCCEEDED)
    chosen = rows.filter(pk=segment["analysis_id"]).first() if segment.get("analysis_id") else None
    if chosen and chosen.result.get("audio_quality"):
        return chosen
    return rows.filter(profile__audio_quality__version=VERSION).order_by("-number").first()


def freeze(segments, recipe):
    """Resolve evidence and effective numbers once, at new edit creation."""
    from .models import SourceAsset
    if "dialogue" in recipe:
        result = {"version": VERSION, "segments": [], "ducking": recipe.get("ducking", {"enabled":False}),
                  "dialogue": []}
        # Dialogue replaces linked audio; only audible independent placements
        # participate in M8 treatment and ducking.
        result["dialogue"] = freeze(recipe["dialogue"], {k: v for k,v in recipe.items() if k != "dialogue"}
                                      | {"ducking": result["ducking"]})["segments"]
        return result
    if "treatment" not in recipe and "ducking" not in recipe and not any("audio_treatment" in s for s in segments):
        return {}
    result = {"version": VERSION, "segments": [], "ducking": recipe.get("ducking", {"enabled":False})}
    for segment in segments:
        source = SourceAsset.objects.get(pk=segment["source_id"])
        requested = {**recipe.get("treatment", {"denoise":"off","normalize":False,"compress":False}),
                     **segment.get("audio_treatment", {})}
        row = evidence_for(segment, source) if source.has_audio else None
        evidence = row.result.get("audio_quality", {}) if row else {}
        speech = merge([(max(a, segment["start_ms"])-segment["start_ms"], min(b, segment["end_ms"])-segment["start_ms"])
                        for a,b in evidence.get("speech_intervals", [])])
        active = source.has_audio and segment.get("source_gain_db", recipe.get("source_gain_db",0)) > -60
        mode = requested["denoise"]
        floor = evidence.get("noise_floor_dbfs")
        if mode == "auto":
            mode = "light" if speech and floor is not None and -55 <= floor <= -25 else "off"
        gain = 0.0
        level, peak = evidence.get("speech_rms_dbfs"), evidence.get("peak_dbfs")
        if active and speech and requested["normalize"] and level is not None and peak is not None and level > -55:
            # Fixed gain, no aggressive boosts or boosts into clipping.
            gain = round(max(-12., min(6., -20-level, -2-peak)), 2)
        result["segments"].append({"analysis_id":str(row.id) if row else None,
            "evidence_state":evidence.get("state","reanalysis_required" if source.has_audio else "no_audio"),
            "requested":requested, "denoise":mode if active else "off",
            "noise_floor_dbfs":max(-80.,min(-20.,floor if floor is not None else -45.)),
            "normalization_gain_db":gain, "compress":bool(active and requested["compress"]),
            "speech_intervals":speech if active else []})
    return result


def suggest(project_id, segments):
    from .media import validate_segments, _get
    from .models import Project
    project = _get(Project, project_id)
    normalized, _ = validate_segments(project.id, segments)
    recipe = {"treatment":dict(DEFAULT), "ducking":dict(DEFAULT_DUCKING)}
    return {"audio":recipe, "processing":freeze(normalized,recipe),
            "note":"Merge these audio fields with the desired existing music cues; no edit created."}


def inspect_mix(edit_id):
    from .media import _get
    from .models import EditVersion
    edit = _get(EditVersion, edit_id)
    return {"edit_id":str(edit.id),"audio":edit.audio,"processing":edit.audio_processing,
            "state":"frozen" if edit.audio_processing else "legacy"}


def rendition_plan(frozen, timeline, fps, dialogue=None):
    """Map speech from segment-relative milliseconds to actual output clock."""
    if not frozen:
        return {}
    result = {**frozen}
    treatments = frozen["segments"]
    if treatments and any("recipe_segment_index" in segment for segment in timeline):
        # Apply identical frozen treatment to every ramp piece, while
        # intersecting speech evidence with its actual source interval.
        treatments = []
        for segment in timeline:
            original = frozen["segments"][segment["recipe_segment_index"]]
            offset = segment["recipe_source_offset_ms"]
            length = segment["end_ms"]-segment["start_ms"]
            speech = merge([(max(a,offset)-offset,min(b,offset+length)-offset)
                            for a,b in original["speech_intervals"]])
            treatments.append({**original,"speech_intervals":speech})
        result["segments"] = treatments
    duck = frozen["ducking"]
    speech = []
    if duck.get("enabled"):
        for segment, treatment in zip(timeline,treatments):
            start = segment["output_start_frame"] * 1000 / fps
            from .editorial import source_offset_ms
            length = segment.get("source_playback_frames", segment["output_end_frame"]-segment["output_start_frame"]) * 1000 / fps
            for a,b in treatment["speech_intervals"]:
                speech.append((round(start+min(source_offset_ms(segment,a),length)),
                               round(start+min(source_offset_ms(segment,b),length))))
        for cue in dialogue or []:
            treatment = frozen["dialogue"][cue["cue_index"]]
            start = cue["output_start_sample"] / 48
            length = cue["play_samples"] / 48
            for a,b in treatment["speech_intervals"]:
                speech.append((round(start+min(a,length)), round(start+min(b,length))))
        # Close gaps shorter than an attack+release; no overlapping envelopes.
        gap = duck["attack_ms"]+duck["release_ms"]
        speech = merge(speech, gap)
        # Bound filter-expression complexity for unusually dense transcripts.
        # Coalesce short gaps rather than truncating late speech.
        while len(speech) > 128:
            gap *= 2
            speech = merge(speech, gap)
    result["ducking"] = {**duck, "output_speech_intervals": speech}
    return result


def source_filters(plan):
    if not plan:
        return ""
    filters = []
    if plan["denoise"] != "off":
        # afftdn has a 25 ms FFT latency at the renderer's canonical 48 kHz.
        # Flush its tail and drop the leading delay instead of shifting speech.
        filters.append(f"apad=pad_len=1200,afftdn=nr={LEVELS[plan['denoise']]}:nf={plan['noise_floor_dbfs']}:tn=0,"
                       "atrim=start_sample=1200,asetpts=N/SR/TB")
    if plan["normalization_gain_db"]:
        filters.append(f"volume={plan['normalization_gain_db']}dB")
    if plan["compress"]:
        filters.append("acompressor=threshold=0.125:ratio=2:attack=20:release=200:makeup=1")
    return "".join(","+f for f in filters)


def duck_filter(duck):
    if not duck or not duck.get("enabled") or not duck.get("depth_db"):
        return ""
    attack, release = duck["attack_ms"]/1000, duck["release_ms"]/1000
    # At most 120 seconds per edit; merged gaps ensure bounded expression size.
    terms = [f"clip((t-({a/1000-attack:.6f}))/{attack:.6f},0,1)*clip((({b/1000+release:.6f})-t)/{release:.6f},0,1)"
             for a,b in duck["output_speech_intervals"]]
    if not terms:
        return ""
    return ",asetnsamples=n=480:p=0,volume='pow(10,-%s*clip(%s,0,1)/20)':eval=frame" % (duck["depth_db"], "+".join(terms))
