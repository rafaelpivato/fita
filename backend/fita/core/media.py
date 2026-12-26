"""M1 domain operations; shared by the private web API and MCP."""
import hashlib
import json
import math
import shutil
import subprocess
import uuid
from pathlib import Path

from django.conf import settings
from django.db import transaction

from . import editorial, music, configuration, execution, visual
from .models import Collection, Project, SourceAsset, Composition, EditVersion, Rendition, Job


class MediaError(ValueError):
    """Safe, user-facing media validation error."""


def _uuid(value):
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError, AttributeError):
        raise MediaError("Invalid ID") from None


def _get(model, value):
    try:
        return model.objects.get(pk=_uuid(value))
    except model.DoesNotExist:
        raise MediaError(f"{model.__name__} not found") from None


def _name(value):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= 120:
        raise MediaError("Name must contain 1–120 characters")
    return value.strip()


def collection_data(row):
    return {"id": str(row.id), "name": row.name}


def project_data(row):
    return {"id": str(row.id), "collection_id": str(row.collection_id), "name": row.name,
            "transcription_language": row.transcription_language}


def source_data(row):
    latest = row.analyses.select_related("job").order_by("-number").first()
    return source_with_analysis(row, latest)


def source_with_analysis(row, latest):
    from .analysis import summary
    return {"id": str(row.id), "project_id": str(row.project_id), "name": row.name,
            "analysis": summary(latest) if latest else None,
            "size_bytes": row.size_bytes, "sha256": row.sha256, "mime_type": row.mime_type,
            "duration_ms": row.duration_ms, "width": row.width, "height": row.height,
            "has_audio": row.has_audio, "original_asset_id": str(row.original_asset_id or row.id), "reused": bool(row.original_asset_id)}


def edit_data(row, *, renditions=None):
    if renditions is None:
        keys = ("id", "kind", "state", "error", "progress", "stage", "cancel_requested", "artifacts_purged")
        renditions = [{k: j[k] for k in keys} for j in edit_renditions(row.id)]
    return {"id": str(row.id), "composition_id": str(row.composition_id), "number": row.number,
            "project_id": str(row.composition.project_id), "created_at": row.created_at.isoformat(),
            "duration_ms": row.duration_ms, "segments": row.segments, "audio": row.audio,
            "audio_processing": row.audio_processing, "video": row.video, "renditions": renditions}


def edit_renditions(edit_id):
    edit = _get(EditVersion, edit_id)
    from .jobs import serialize
    jobs = Job.objects.filter(rendition__edit=edit).select_related("rendition__edit__composition")
    return [serialize(job) for job in jobs.order_by("-created_at")[:20]]


def composition_data(row):
    latest = row.versions.order_by("-number").first()
    return {"id": str(row.id), "project_id": str(row.project_id), "name": row.name,
            "latest_version": edit_data(latest) if latest else None}


def collections(limit=100):
    return [collection_data(x) for x in Collection.objects.order_by("-created_at")[:limit]]


def projects(limit=100):
    return [project_data(x) for x in Project.objects.order_by("-created_at")[:limit]]


def create_collection(name):
    return collection_data(Collection.objects.create(name=_name(name)))


def _project_language(value):
    from .transcribe import normalize_language
    try:
        return normalize_language(value)
    except ValueError as exc:
        raise MediaError(str(exc)) from None


def create_project(collection_id, name, transcription_language="auto"):
    return project_data(Project.objects.create(collection=_get(Collection, collection_id), name=_name(name),
                                               transcription_language=_project_language(transcription_language)))


@transaction.atomic
def rename_collection(collection_id, name):
    row = _get(Collection, collection_id)
    row.name = _name(name)
    row.save(update_fields=["name"])
    return collection_data(row)


@transaction.atomic
def update_project(project_id, name=None, collection_id=None, transcription_language=None):
    row = _get(Project, project_id)
    if name is not None:
        row.name = _name(name)
    if collection_id is not None:
        row.collection = _get(Collection, collection_id)
    if transcription_language is not None:
        row.transcription_language = _project_language(transcription_language)
    row.save(update_fields=["name", "collection", "transcription_language"])
    return project_data(row)


@transaction.atomic
def reuse_source(project_id, source_id):
    project = _get(Project, project_id)
    source = _get(SourceAsset, source_id)
    canonical = source.original_asset_id or source.id
    from django.db.models import Q
    existing = project.sources.filter(Q(pk=canonical) | Q(original_asset_id=canonical)).first()
    if existing:
        return source_data(existing)
    if not source_path(canonical).is_file():
        raise MediaError("Original media is missing")
    metadata = {key: getattr(source, key) for key in ("name", "size_bytes", "sha256", "mime_type", "duration_ms", "width", "height", "has_audio")}
    row = SourceAsset.objects.create(project=project, original_asset_id=canonical, **metadata)
    from .analysis import queue_analysis
    queue_analysis(row.id, initial=True)
    return source_data(row)


def project_detail(project_id):
    project = _get(Project, project_id)
    return {"project": project_data(project),
            "sources": [source_data(x) for x in project.sources.order_by("-created_at")[:100]],
            "compositions": [composition_data(x) for x in project.compositions.order_by("-created_at")[:100]]}


def source_dir(asset_id):
    return settings.DATA_DIR / "sources" / str(_uuid(asset_id))


def source_path(asset_id):
    canonical = SourceAsset.objects.filter(pk=_uuid(asset_id)).values_list("original_asset_id", flat=True).first()
    return source_dir(canonical or asset_id) / "original"


# Disallow playlists, network protocols and arbitrary demuxers. Input names
# are server-generated, and no user-controlled filter or command is executed.
INPUT_OPTIONS = ["-protocol_whitelist", "file,pipe", "-format_whitelist", "mov,matroska,webm"]


def probe(path):
    try:
        result = subprocess.run(["ffprobe", "-v", "error", *INPUT_OPTIONS,
                                 "-show_format", "-show_streams", "-of", "json", str(path)],
                                check=True, timeout=20, capture_output=True)
        info = json.loads(result.stdout)
        streams = info["streams"]
        video = next(x for x in streams if x.get("codec_type") == "video" and not x.get("disposition", {}).get("attached_pic"))
        width, height = int(video["width"]), int(video["height"])
        duration = float(video.get("duration") or info["format"].get("duration"))
        duration_ms = math.floor(duration * 1000 + 1e-6)
        if not (0 < duration_ms <= settings.MAX_SOURCE_MS and 0 < width <= 7680 and 0 < height <= 7680):
            raise ValueError
        fmt = info["format"]["format_name"].split(",")
        mime = "video/mp4" if "mov" in fmt else "video/webm" if "webm" in fmt else "video/x-matroska"
        # FFprobe exposes the exact demuxer group, not a reliable original extension.
        return {"duration_ms": duration_ms, "width": width, "height": height,
                "mime_type": mime, "has_audio": any(x.get("codec_type") == "audio" for x in streams)}
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError, StopIteration, OverflowError):
        raise MediaError("Unsupported video, missing video duration, or media exceeds M1 limits") from None


def import_source(project_id, upload):
    project = _get(Project, project_id)
    if not upload or not 0 < upload.size <= settings.MAX_UPLOAD_BYTES:
        raise MediaError(f"Upload must be between 1 byte and {settings.MAX_UPLOAD_BYTES} bytes")
    asset_id = uuid.uuid4()
    directory = source_dir(asset_id)
    directory.mkdir(parents=True, mode=0o700)
    target = source_path(asset_id)
    temp = directory / "upload.tmp"
    digest = hashlib.sha256()
    total = 0
    try:
        with temp.open("xb") as output:
            for chunk in upload.chunks():
                total += len(chunk)
                if total > settings.MAX_UPLOAD_BYTES:
                    raise MediaError("Upload exceeds limit")
                digest.update(chunk)
                output.write(chunk)
        if total != upload.size:
            raise MediaError("Incomplete upload")
        metadata = probe(temp)
        name = Path(upload.name.replace("\\", "/")).name[:255] or "source"
        if metadata["mime_type"] == "video/webm" and not name.lower().endswith(".webm"):
            metadata["mime_type"] = "video/x-matroska"
        temp.replace(target)
        with transaction.atomic():
            row = SourceAsset.objects.create(id=asset_id, project=project, name=name, size_bytes=total,
                                             sha256=digest.hexdigest(), **metadata)
            from .analysis import queue_analysis
            queue_analysis(row.id, initial=True)
    except Exception:
        shutil.rmtree(directory, ignore_errors=True)
        raise
    return source_data(row)


def validate_segments(project_id, segments):
    if not isinstance(segments, list) or not 1 <= len(segments) <= settings.MAX_SEGMENTS:
        raise MediaError(f"Provide 1–{settings.MAX_SEGMENTS} segments")
    validated = []
    duration = 0
    preview_fps = configuration.processing()["preview_fps"]
    for segment in segments:
        if not isinstance(segment, dict) or not {"source_id", "start_ms", "end_ms"} <= set(segment) or set(segment) - {"source_id", "start_ms", "end_ms", "fade_in_ms", "fade_out_ms", "zoom_start", "zoom_end", "captions", "analysis_id", "source_gain_db", "audio_treatment", "speed", "freeze_ms", "speed_ramp", "crop", "focus", "color", "transition_out", "audio_fade_in_ms", "audio_fade_out_ms"}:
            raise MediaError("Each segment requires source_id, start_ms and end_ms")
        source = _get(SourceAsset, segment["source_id"])
        begin, end = segment["start_ms"], segment["end_ms"]
        if source.project_id != project_id:
            raise MediaError("All sources must belong to the composition's project")
        if type(begin) is not int or type(end) is not int or not 0 <= begin < end <= source.duration_ms:
            raise MediaError("Segment requires integer milliseconds within the source duration")
        # A preview must be long enough to contain at least one output frame.
        normalized = {"source_id": str(source.id), "start_ms": begin, "end_ms": end,
                      **editorial.validate_effects(segment, source), **visual.segment_options(segment)}
        if any(editorial.moving_ms(piece) < math.ceil(1000 / preview_fps) for piece in editorial.ramp_pieces(normalized)):
            raise MediaError("Moving segment is shorter than one preview frame")
        duration += editorial.segment_duration_ms(normalized)
        validated.append(normalized)
    if sum(len(editorial.ramp_pieces(s)) for s in validated) > 48:
        raise MediaError("Composition exceeds 48 internal playback pieces")
    if sum(len(s.get("captions", [])) for s in validated) > 100:
        raise MediaError("Composition exceeds 100 captions")
    if sum(len(c.get("word_timings",[])) for s in validated for c in s.get("captions",[]))>300:
        raise MediaError("Composition exceeds 300 caption word timings")
    # Bound the amount of source playback as well as the shorter overlap result.
    overlap = editorial.transition_overlap(validated)
    if duration > settings.MAX_COMPOSITION_MS:
        raise MediaError("Composition exceeds the duration limit")
    if overlap:
        # Fail early at the configured preview/export rates, before queuing.
        for fps in {preview_fps, configuration.processing()["export_fps"]}:
            editorial.plan(validated,fps)
    return validated, duration-overlap


@transaction.atomic
def create_composition(project_id, name, segments, audio=None, video=None):
    project = _get(Project, project_id)
    normalized, duration = validate_segments(project.id, segments)
    audio_recipe = music.validate({} if audio is None else audio, duration, project.id)
    from .audio_processing import freeze
    processing = freeze(normalized, audio_recipe)
    video_recipe = visual.validate({} if video is None else video, duration)
    composition = Composition.objects.create(project=project, name=_name(name))
    version = EditVersion.objects.create(composition=composition, number=1, segments=normalized, duration_ms=duration,
                                         audio=audio_recipe, audio_processing=processing, video=video_recipe)
    return edit_data(version)


@transaction.atomic
def revise_composition(composition_id, segments, audio=None, video=None, base_edit_id=None):
    composition = _get(Composition, composition_id)
    latest = composition.versions.order_by("-number").first()
    if base_edit_id is not None and (not latest or latest.id != _uuid(base_edit_id)):
        raise MediaError("A newer version exists. Re-read list_edit_versions before revising.")
    normalized, duration = validate_segments(composition.project_id, segments)
    number = latest.number if latest else 0
    audio_recipe = music.validate((latest.audio if latest else {}) if audio is None else audio, duration, composition.project_id)
    from .audio_processing import freeze
    video_recipe = visual.validate((latest.video if latest else {}) if video is None else video, duration)
    version = EditVersion.objects.create(composition=composition, number=number + 1,
                                         segments=normalized, duration_ms=duration, audio=audio_recipe,
                                         audio_processing=freeze(normalized, audio_recipe), video=video_recipe)
    return edit_data(version)


def composition_versions(composition_id):
    composition = _get(Composition, composition_id)
    return {"composition": composition_data(composition),
            "versions": [edit_data(x) for x in composition.versions.order_by("-number")[:100]]}


@transaction.atomic
def queue_rendition(edit_id, mode="preview"):
    if mode not in ("preview", "export"):
        raise MediaError("Invalid rendition mode")
    edit = _get(EditVersion, edit_id)
    if Job.objects.filter(state__in=[Job.State.QUEUED, Job.State.RUNNING]).count() >= 20:
        raise MediaError("Job queue is full; try again after current jobs finish")
    processing = configuration.processing()
    profile = {key: processing[f"{mode}_{key}"] for key in ("width", "height", "fps")}
    profile.update(mode=mode, **editorial.plan(edit.segments, profile["fps"]))
    visual.prepare(profile, edit.video)
    if edit.audio or edit.audio_processing or any(set(segment) & {"source_gain_db", "speed", "freeze_ms", "speed_ramp", "transition_out", "audio_fade_in_ms", "audio_fade_out_ms"} for segment in edit.segments):
        profile["audio"] = music.plan(edit.audio or {"source_gain_db": 0}, profile["output_frames"], profile["fps"])
    if edit.audio_processing:
        from .audio_processing import rendition_plan
        profile["audio"]["processing"] = rendition_plan(edit.audio_processing, profile["timeline"], profile["fps"], profile["audio"].get("dialogue"))
    rendition = Rendition.objects.create(edit=edit, profile=profile)
    job = Job.objects.create(kind=f"composition_{mode}", rendition=rendition)
    from .jobs import process_job, serialize
    transaction.on_commit(lambda: process_job(str(job.id)), robust=True)
    return serialize(job)


def render_preview(job):
    """Normalize inputs and concatenate a bounded edit in a single encoding."""
    from .jobs import artifact_dir
    rendition = job.rendition
    profile = rendition.profile
    width, height, fps = [int(profile[k]) for k in ("width", "height", "fps")]
    segments = profile["timeline"]
    sources = [_get(SourceAsset, s["source_id"]) for s in segments]
    audio_plan = profile.get("audio", {})
    has_audio = "dialogue" not in audio_plan and any(source.has_audio for source in sources)
    target = artifact_dir(job.id)
    target.mkdir(parents=True, exist_ok=True, mode=0o700)
    mode = "export" if job.kind == "composition_export" else "preview"
    temp = target / f"{mode}.tmp.mp4"
    subtitle = target / "captions.ass"
    args = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-nostdin", "-filter_complex_threads", "1"]
    filters, labels = [], []
    has_transitions = any(s.get("transition_out") for s in segments)
    for i, (segment, source) in enumerate(zip(segments, sources)):
        start = f'{segment["start_ms"]/1000:.3f}'
        duration = f'{(segment["end_ms"]-segment["start_ms"])/1000:.3f}'
        count = segment["output_end_frame"] - segment["output_start_frame"]
        output_duration = f"{count/fps:.9f}"
        moving_count = segment.get("source_playback_frames", count)
        moving_duration = f"{moving_count/fps:.9f}"
        speed = segment.get("speed", 1)
        video_pts = "PTS-STARTPTS" if speed == 1 else f"(PTS-STARTPTS)/{speed}"
        tempo = "" if speed == 1 else f",atempo={speed},asetpts=N/SR/TB"
        # Freeze the final moving frame; the added hold is silent.
        hold_audio = (f",apad=whole_dur={moving_duration},atrim=duration={moving_duration}"
                      if segment.get("freeze_ms") else "")
        args.extend([*INPUT_OPTIONS, "-ss", start, "-t", duration, "-threads", "1", "-i", str(source_path(source.id))])
        zoom_start, zoom_end = segment.get("zoom_start", 1), segment.get("zoom_end", segment.get("zoom_start", 1))
        zoom_effect = ""
        if zoom_start != 1 or zoom_end != 1:
            zoom_effect = (f",zoompan=z='{zoom_start}+({zoom_end}-{zoom_start})*on/{max(1,moving_count-1)}':"
                        f"x='iw/2-iw/zoom/2':y='ih/2-ih/zoom/2':d=1:s={width}x{height}:fps={fps},setsar=1")
        # Explicitly repeat the last moving frame; tpad after setpts can
        # lose the frame rate on some FFmpeg builds.
        freeze_effect = (f",loop=loop={count-moving_count}:size=1:start={moving_count-1},"
                         f"trim=end_frame={count},setpts=N/({fps}*TB)"
                         if moving_count < count else "")
        effects = ""
        fade_in = min(count, editorial.frames(segment.get("fade_in_ms", 0), fps))
        fade_out = min(count - fade_in, editorial.frames(segment.get("fade_out_ms", 0), fps))
        if fade_in:
            effects += f",fade=t=in:s=0:n={max(1,fade_in-1)}"
        if fade_out:
            effects += f",fade=t=out:s={max(0,count-fade_out-1)}:n={fade_out}"
        audio_effects = ""
        audio_in = min(count/fps,segment.get("audio_fade_in_ms",fade_in/fps*1000)/1000)
        audio_out = max(0,min(count/fps-audio_in,segment.get("audio_fade_out_ms",fade_out/fps*1000)/1000))
        if audio_in:
            audio_effects += f",afade=t=in:st=0:d={audio_in:.9f}"
        if audio_out:
            audio_effects += f",afade=t=out:st={count/fps-audio_out:.9f}:d={audio_out:.9f}"
        transition_format = f",format=yuv444p,settb=1/{fps},setpts=N,fps={fps}" if has_transitions else ""
        filters.append(f"[{i}:V:0]trim=duration={duration},setpts={video_pts},"
                       f"{visual.geometry(segment,profile.get('video',{}),width,height)},setsar=1,fps={fps}:start_time=0,"
                       f"tpad=stop_mode=clone:stop_duration={moving_duration},trim=end_frame={moving_count},"
                       f"setpts=N/({fps}*TB),format=yuv420p{visual.grade(segment)}{zoom_effect}{freeze_effect}{effects}{transition_format}[v{i}]")
        labels.append(f"[v{i}]")
        if has_audio:
            if source.has_audio:
                gain = segment.get("source_gain_db", audio_plan.get("source_gain_db", 0))
                if gain:
                    audio_effects += f",volume={gain}dB"
                from .audio_processing import source_filters
                treatment = audio_plan.get("processing",{}).get("segments",[])
                treatment_filter = source_filters(treatment[i]) if treatment else ""
                filters.append(f"[{i}:a:0]atrim=duration={duration},"
                               f"aresample=48000:async=1:first_pts=0,aformat=sample_fmts=fltp:channel_layouts=stereo{treatment_filter}{tempo}{hold_audio},"
                               f"apad=whole_dur={output_duration},atrim=duration={output_duration}{audio_effects}[a{i}]")
            else:
                filters.append(f"anullsrc=r=48000:cl=stereo,atrim=duration={output_duration},asetpts=PTS-STARTPTS[a{i}]")
            labels.append(f"[a{i}]")
    captions = bool(profile.get("caption_timeline"))
    video_label = "joinedv"
    audio_label = "joined_audio" if audio_plan else "outa"
    if has_transitions:
        from .transitions import join
        join(filters,segments,fps,has_audio,video_label,audio_label)
    else:
        filters.append("".join(labels) + f"concat=n={len(segments)}:v=1:a={int(has_audio)}[{video_label}]" + (f"[{audio_label}]" if has_audio else ""))
    final_audio = music.mix(args, filters, audio_plan, has_audio, len(segments))
    # Re-anchor the joined video to the canonical output frame clock.
    # Audio padding and concat timestamps must never shorten the last frame.
    filters.append(f"[joinedv]settb=1/{fps},setpts=N" + ("[captionv]" if captions else "[outv]"))
    if captions:
        filters.append("[captionv]ass=filename=captions.ass[outv]")
    args.extend(["-filter_complex", ";".join(filters), "-map", "[outv]", "-c:v", "libx264",
                 "-threads", "1", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-r", str(fps), "-fps_mode", "cfr"])
    if final_audio:
        args.extend(["-map", f"[{final_audio}]", "-c:a", "aac", "-b:a", "96k"])
    else:
        args.append("-an")
    args.extend(["-movflags", "+faststart", str(temp)])
    try:
        if captions:
            subtitle.write_text(editorial.ass_text(profile), encoding="utf-8")
        duration = profile["output_frames"]/fps
        timeout = max(140, min(1200, math.ceil(duration*width*height*fps/(360*640*12)*3)))
        execution.run(args, cwd=target, check=True, timeout=timeout, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                      progress=("rendering",5,90,duration))
        execution.checkpoint("verifying", 92)
        if not temp.is_file() or not temp.stat().st_size:
            raise MediaError("Empty rendition")
        actual = execution.run(["ffprobe", "-v", "error", *INPUT_OPTIONS, "-select_streams", "v:0",
                                 "-show_entries", "stream=nb_frames,duration", "-of", "json", str(temp)],
                                check=True, timeout=15, capture_output=True)
        video = json.loads(actual.stdout)["streams"][0]
        if (int(video["nb_frames"]) != profile["output_frames"]
                or abs(float(video["duration"]) - profile["output_frames"] / fps) > .01):
            raise MediaError(f"Rendition duration or frame count does not match the planned timeline: expected {profile['output_frames']} frames, got {video['nb_frames']} ({video['duration']}s)")
        if audio_plan and final_audio:
            audio = execution.run(["ffprobe", "-v", "error", *INPUT_OPTIONS, "-select_streams", "a:0",
                                    "-show_entries", "stream=duration", "-of", "csv=p=0", str(temp)],
                                   check=True, timeout=15, capture_output=True)
            if abs(float(audio.stdout.strip()) - audio_plan["output_samples"] / music.SAMPLE_RATE) > .03:
                raise MediaError("Rendered audio does not match the planned duration")
        execution.checkpoint("publishing", 97)
        temp.replace(target / f"{mode}.mp4")
    finally:
        temp.unlink(missing_ok=True)
        subtitle.unlink(missing_ok=True)
