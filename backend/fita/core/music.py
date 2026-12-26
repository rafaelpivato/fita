"""Private, owner-authorized audio library and deterministic timeline mixing."""
import hashlib
import json
import math
import shutil
import subprocess
import uuid
from pathlib import Path

from django.conf import settings
from django.db import IntegrityError, transaction

from .models import MusicAsset

SAMPLE_RATE = 48000
AUDIO_INPUT = ["-protocol_whitelist", "file,pipe", "-format_whitelist", "mp3,wav,mov,flac,ogg,matroska,webm,aac"]
FORMATS = {"mp3": "audio/mpeg", "wav": "audio/wav", "mov": "audio/mp4",
           "flac": "audio/flac", "ogg": "audio/ogg", "matroska": "audio/webm",
           "aac": "audio/aac"}


def path(identifier):
    from .media import _uuid
    return settings.DATA_DIR / "music" / str(_uuid(identifier)) / "original"


def data(row):
    return {"id": str(row.id), "name": row.name, "duration_ms": row.duration_ms,
            "size_bytes": row.size_bytes, "sha256": row.sha256, "mime_type": row.mime_type,
            "created_at": row.created_at.isoformat(), "authorized": True,
            "catalog_key": row.catalog_key, "metadata": row.metadata or {"origin": "owner_upload", "permissions": "Owner confirmed permission on upload; details not recorded."}}


def library(query="", mood=""):
    from .catalog import matches
    from .media import MediaError
    if not isinstance(query, str) or len(query) > 200 or not isinstance(mood, str) or len(mood) > 80:
        raise MediaError("Invalid search filter")
    result = []
    for row in MusicAsset.objects.order_by("-created_at").iterator(chunk_size=100):
        item = data(row)
        if matches(item, query, mood):
            result.append(item)
            if len(result) == 100:
                break
    return result


def inspect(identifier):
    from .media import _get
    return data(_get(MusicAsset, identifier))


def probe(file):
    from .media import MediaError
    try:
        result = subprocess.run(["ffprobe", "-v", "error", *AUDIO_INPUT,
                                 "-show_format", "-show_streams", "-of", "json", str(file)],
                                check=True, timeout=20, capture_output=True)
        info = json.loads(result.stdout)
        sound = [s for s in info["streams"] if s.get("codec_type") == "audio"]
        if len(sound) != 1 or any(s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic")
                                  for s in info["streams"]):
            raise ValueError
        stream = sound[0]
        duration = math.floor(float(stream.get("duration") or info["format"]["duration"]) * 1000 + 1e-6)
        if not 0 < duration <= settings.MAX_SOURCE_MS or not 1 <= int(stream["channels"]) <= 8:
            raise ValueError
        mime = next(FORMATS[k] for k in info["format"]["format_name"].split(",") if k in FORMATS)
        return {"duration_ms": duration, "mime_type": mime}
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError, StopIteration, OverflowError):
        raise MediaError("Upload a supported audio-only file within the media duration limit") from None


def import_audio(upload, authorized, metadata=None, catalog_key=None, expected_sha=None):
    from .media import MediaError
    if authorized is not True:
        raise MediaError("Confirm that you have permission to use the uploaded audio")
    if catalog_key:
        existing = MusicAsset.objects.filter(catalog_key=catalog_key).first()
        if existing:
            return data(existing)
    if not upload or not 0 < upload.size <= settings.MAX_UPLOAD_BYTES:
        raise MediaError("Audio upload exceeds the media size limit")
    identifier = uuid.uuid4()
    target = path(identifier)
    target.parent.mkdir(parents=True, mode=0o700)
    temp = target.with_name("upload.tmp")
    digest = hashlib.sha256()
    total = 0
    try:
        with temp.open("xb") as output:
            for chunk in upload.chunks():
                total += len(chunk)
                if total > settings.MAX_UPLOAD_BYTES:
                    raise MediaError("Audio upload exceeds the media size limit")
                digest.update(chunk)
                output.write(chunk)
        if total != upload.size:
            raise MediaError("Incomplete audio upload")
        if expected_sha and digest.hexdigest() != expected_sha:
            raise MediaError("Catalog asset checksum mismatch")
        media_metadata = probe(temp)
        name = Path(upload.name.replace("\\", "/")).name[:255] or "audio"
        temp.replace(target)
        row = MusicAsset.objects.create(id=identifier, name=name, size_bytes=total,
                                        sha256=digest.hexdigest(), catalog_key=catalog_key,
                                        metadata=metadata or {}, **media_metadata)
    except IntegrityError:
        shutil.rmtree(target.parent, ignore_errors=True)
        if catalog_key:
            row = MusicAsset.objects.filter(catalog_key=catalog_key).first()
            if row:
                return data(row)
        raise
    except Exception:
        shutil.rmtree(target.parent, ignore_errors=True)
        raise
    from .music_analysis import queue
    transaction.on_commit(lambda: queue(row.id, initial=True), robust=True)
    return data(row)


def validate_gain(value, maximum=12):
    from .media import MediaError
    if type(value) not in (int, float) or not -60 <= value <= maximum:
        raise MediaError(f"Gain must be between -60 and {maximum} dB")
    return float(value)


def validate(recipe, duration_ms, project_id=None):
    """Validate absolute source and edited-output milliseconds; an empty recipe is legacy audio."""
    from .media import MediaError, _get
    if not isinstance(recipe, dict) or set(recipe) - {"source_gain_db", "background", "backgrounds", "treatment", "ducking", "dialogue"}:
        raise MediaError("Audio recipe accepts source_gain_db, background or backgrounds, treatment, ducking and dialogue")
    if not recipe:
        return {}
    result = {}

    def ms(value, lo, hi, label):
        if type(value) is not int or not lo <= value <= hi:
            raise MediaError(f"{label} must be integer milliseconds in the allowed interval")
        return value

    from .audio_processing import validate_treatment, validate_ducking
    if "treatment" in recipe:
        result["treatment"] = validate_treatment(recipe["treatment"])
    if "ducking" in recipe:
        result["ducking"] = validate_ducking(recipe["ducking"])
    if "source_gain_db" in recipe:
        result["source_gain_db"] = validate_gain(recipe["source_gain_db"])
    if "dialogue" in recipe:
        from .dialogue import validate as validate_dialogue
        result["dialogue"] = validate_dialogue(recipe["dialogue"], project_id, duration_ms, result.get("source_gain_db", 0))
    if "background" in recipe and "backgrounds" in recipe:
        raise MediaError("Use background or backgrounds, not both")

    def validate_track(track, explicit=False):
        keys = {"music_id", "start_ms", "end_ms", "output_start_ms", "output_end_ms",
                "gain_db", "gain_keyframes", "fade_in_ms", "fade_out_ms", "loop"}
        if not isinstance(track, dict) or "music_id" not in track or set(track) - keys:
            raise MediaError("Background track requires music_id and valid track options")
        if explicit and not {"output_start_ms", "output_end_ms"} <= set(track):
            raise MediaError("Each background in backgrounds requires explicit output start and end")
        asset = _get(MusicAsset, track["music_id"])
        begin = ms(track.get("start_ms", 0), 0, asset.duration_ms - 1, "Music start")
        end = ms(track.get("end_ms", asset.duration_ms), begin + 1, asset.duration_ms, "Music end")
        start = ms(track.get("output_start_ms", 0), 0, duration_ms - 1, "Output start")
        finish = ms(track.get("output_end_ms", duration_ms), start + 1, duration_ms, "Output end")
        loop = track.get("loop", False)
        if type(loop) is not bool:
            raise MediaError("Loop must be boolean")
        length = finish - start if loop else min(end - begin, finish - start)
        # Refuse pathological tiny loops, even if requested by an agent.
        if loop and end - begin < 100:
            raise MediaError("Loop clip must be at least 100 ms")
        fade_in = ms(track.get("fade_in_ms", 0), 0, length, "Music fade in")
        fade_out = ms(track.get("fade_out_ms", 0), 0, length - fade_in, "Music fade out")
        normalized_track = {"music_id": str(asset.id), "start_ms": begin, "end_ms": end,
                                "output_start_ms": start, "gain_db": validate_gain(track.get("gain_db", -18)),
                                "fade_in_ms": fade_in, "fade_out_ms": fade_out, "loop": loop}
        if "gain_keyframes" in track:
            points = track["gain_keyframes"]
            if not isinstance(points, list) or not 1 <= len(points) <= 32:
                raise MediaError("Provide 1–32 background gain keyframes")
            normalized = []
            previous = -1
            for point in points:
                if not isinstance(point, dict) or set(point) != {"time_ms", "gain_db"}:
                    raise MediaError("Gain keyframes require time_ms and gain_db")
                time = ms(point["time_ms"], previous + 1, length, "Gain keyframe time")
                if not normalized and time != 0:
                    raise MediaError("The first gain keyframe must be at 0 ms")
                normalized.append({"time_ms": time, "gain_db": validate_gain(point["gain_db"])})
                previous = time
            normalized_track["gain_keyframes"] = normalized
            # Keyframes override constant gain; keep the initial gain useful in legacy clients.
            normalized_track["gain_db"] = normalized[0]["gain_db"]
        # Omitted end means the actual rendered video end, including frame rounding.
        if "output_end_ms" in track:
            normalized_track["output_end_ms"] = finish
        return normalized_track, length

    if "background" in recipe:
        result["background"], _ = validate_track(recipe["background"])
    if "backgrounds" in recipe:
        tracks = recipe["backgrounds"]
        if not isinstance(tracks, list) or not 1 <= len(tracks) <= 8:
            raise MediaError("Provide 1–8 background tracks")
        normalized_tracks = []
        previous_end = 0
        for track in tracks:
            item, _ = validate_track(track, explicit=True)
            if item["output_start_ms"] < previous_end:
                raise MediaError("Background tracks must be ordered and have non-overlapping output intervals")
            normalized_tracks.append(item)
            previous_end = item["output_end_ms"]
        result["backgrounds"] = normalized_tracks
    return result


def plan(recipe, frames, fps):
    """Freeze the 48 kHz placement in output samples for this rendition."""
    if not recipe:
        return {}
    total = (frames * SAMPLE_RATE + fps // 2) // fps
    result = {"sample_rate": SAMPLE_RATE, "output_samples": total,
              "source_gain_db": recipe.get("source_gain_db", 0)}
    if "dialogue" in recipe:
        from .dialogue import plan as plan_dialogue
        result["dialogue"] = plan_dialogue(recipe["dialogue"], total)
    def plan_track(track):
        offset = track["output_start_ms"] * 48
        # Integer arithmetic for explicit edited-output endpoints.
        limit = min(total, track["output_end_ms"] * 48) if "output_end_ms" in track else total
        clip = (track["end_ms"] - track["start_ms"]) * 48
        playing = min(limit - offset, clip) if not track["loop"] else limit - offset
        # Nearest-frame quantization can shorten the nominal edit by half a
        # frame. Skip cues entirely outside that rendered interval.
        if playing <= 0:
            return None
        return {**track, "output_start_sample": offset,
                "output_end_sample": offset + playing,
                "play_samples": playing, "clip_samples": clip}
    if "background" in recipe:
        planned = plan_track(recipe["background"])
        if planned is not None:
            result["background"] = planned
    if "backgrounds" in recipe:
        result["backgrounds"] = [planned for track in recipe["backgrounds"]
                                 if (planned := plan_track(track)) is not None]
    return result


def envelope_filter(points):
    """Interpolate in dB over the track's playback clock, before output delay."""
    expression = str(points[-1]["gain_db"])
    for left, right in reversed(list(zip(points, points[1:]))):
        start = left["time_ms"] / 1000
        end = right["time_ms"] / 1000
        gain = left["gain_db"]
        delta = right["gain_db"] - gain
        expression = f"if(lt(t,{end:.3f}),{gain}+({delta})*(t-{start:.3f})/{end-start:.3f},{expression})"
    # 10 ms blocks make ramps smooth and independent of decoder frame sizes.
    return f"asetnsamples=n=480:p=0,volume='pow(10,({expression})/20)':eval=frame"


def mix(args, filters, plan, source_audio, input_index):
    """Append only validated numeric filters; return final audio label or None."""
    if not plan:
        return "outa" if source_audio else None
    tracks = plan.get("backgrounds") or ([plan["background"]] if "background" in plan else [])
    total = plan["output_samples"]
    if not source_audio and not tracks and not plan.get("dialogue"):
        return None
    trim = f"apad=whole_len={total},atrim=end_sample={total},asetpts=N/SR/TB"
    labels = []
    if source_audio:
        filters.append(f"[joined_audio]{trim}[speech]")
        labels.append("speech")
    from .dialogue import append_inputs
    dialogue_labels = append_inputs(args, filters, plan, input_index)
    labels.extend(dialogue_labels)
    input_index += len(dialogue_labels)
    for index, track in enumerate(tracks):
        # Decode only the needed original interval. Loop the selected clip,
        # never the rest of the asset; memory is bounded by composition length.
        playing = track["play_samples"]
        clip = min(track["clip_samples"], playing)
        args.extend([*AUDIO_INPUT, "-ss", f"{track['start_ms']/1000:.3f}", "-t", f"{clip/SAMPLE_RATE:.9f}",
                     "-threads", "1", "-i", str(path(track["music_id"]))])
        chain = (f"[{input_index + index}:a:0]aresample={SAMPLE_RATE}:async=1:first_pts=0,"
                 f"aformat=sample_fmts=fltp:channel_layouts=stereo,"
                 f"apad=whole_len={clip},atrim=end_sample={clip},asetpts=N/SR/TB")
        if playing > clip:
            chain += f",aloop=loop=-1:size={clip}:start=0"
        chain += f",atrim=end_sample={playing},asetpts=N/SR/TB"
        chain += "," + (envelope_filter(track["gain_keyframes"]) if "gain_keyframes" in track
                        else f"volume={track['gain_db']}dB")
        # A track clipped at the actual video end may have a shorter
        # playback interval than the recipe's requested fades.
        fade_in_samples = min(playing, track["fade_in_ms"] * 48)
        fade_out_samples = min(playing - fade_in_samples, track["fade_out_ms"] * 48)
        for kind, count in (("in", fade_in_samples), ("out", fade_out_samples)):
            if count:
                start = 0 if kind == "in" else playing - count
                chain += f",afade=t={kind}:ss={start}:ns={count}"
        if track["output_start_sample"]:
            chain += f",adelay={track['output_start_sample']}S:all=1"
        label = f"background{index}"
        from .audio_processing import duck_filter
        filters.append(f"{chain},{trim}{duck_filter(plan.get('processing',{}).get('ducking'))}[{label}]")
        labels.append(label)
    if len(labels) > 1:
        inputs = "".join(f"[{label}]" for label in labels)
        filters.append(f"{inputs}amix=inputs={len(labels)}:duration=longest:normalize=0:dropout_transition=0[mixed]")
        label = "mixed"
    else:
        label = labels[0]
    # Prevent clipping without automatic make-up gain or timing shift.
    filters.append(f"[{label}]alimiter=limit=0.95:level=false:latency=true,{trim}[outa]")
    return "outa"
