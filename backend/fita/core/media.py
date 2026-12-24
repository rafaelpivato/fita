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
    return {"id": str(row.id), "collection_id": str(row.collection_id), "name": row.name}


def source_data(row):
    from .analysis import summary
    latest = row.analyses.select_related("job").order_by("-number").first()
    return {"id": str(row.id), "project_id": str(row.project_id), "name": row.name,
            "analysis": summary(latest) if latest else None,
            "size_bytes": row.size_bytes, "sha256": row.sha256, "mime_type": row.mime_type,
            "duration_ms": row.duration_ms, "width": row.width, "height": row.height,
            "has_audio": row.has_audio}


def edit_data(row):
    return {"id": str(row.id), "composition_id": str(row.composition_id), "number": row.number,
            "duration_ms": row.duration_ms, "segments": row.segments}


def composition_data(row):
    latest = row.versions.order_by("-number").first()
    return {"id": str(row.id), "project_id": str(row.project_id), "name": row.name,
            "latest_version": edit_data(latest) if latest else None}


def collections():
    return [collection_data(x) for x in Collection.objects.order_by("-created_at")[:100]]


def projects():
    return [project_data(x) for x in Project.objects.order_by("-created_at")[:100]]


def create_collection(name):
    return collection_data(Collection.objects.create(name=_name(name)))


def create_project(collection_id, name):
    return project_data(Project.objects.create(collection=_get(Collection, collection_id), name=_name(name)))


def project_detail(project_id):
    project = _get(Project, project_id)
    return {"project": project_data(project),
            "sources": [source_data(x) for x in project.sources.order_by("-created_at")[:100]],
            "compositions": [composition_data(x) for x in project.compositions.order_by("-created_at")[:100]]}


def source_dir(asset_id):
    return settings.DATA_DIR / "sources" / str(_uuid(asset_id))


def source_path(asset_id):
    return source_dir(asset_id) / "original"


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
    for segment in segments:
        if not isinstance(segment, dict) or set(segment) != {"source_id", "start_ms", "end_ms"}:
            raise MediaError("Each segment requires source_id, start_ms and end_ms")
        source = _get(SourceAsset, segment["source_id"])
        begin, end = segment["start_ms"], segment["end_ms"]
        if source.project_id != project_id:
            raise MediaError("All sources must belong to the composition's project")
        if type(begin) is not int or type(end) is not int or not 0 <= begin < end <= source.duration_ms:
            raise MediaError("Segment requires integer milliseconds within the source duration")
        # A preview must be long enough to contain at least one output frame.
        if end - begin < math.ceil(1000 / settings.PROCESSING["preview_fps"]):
            raise MediaError("Segment is shorter than one preview frame")
        duration += end - begin
        validated.append({"source_id": str(source.id), "start_ms": begin, "end_ms": end})
    if duration > settings.MAX_COMPOSITION_MS:
        raise MediaError("Composition exceeds the M1 duration limit")
    return validated, duration


@transaction.atomic
def create_composition(project_id, name, segments):
    project = _get(Project, project_id)
    normalized, duration = validate_segments(project.id, segments)
    composition = Composition.objects.create(project=project, name=_name(name))
    version = EditVersion.objects.create(composition=composition, number=1, segments=normalized, duration_ms=duration)
    return edit_data(version)


@transaction.atomic
def revise_composition(composition_id, segments):
    composition = _get(Composition, composition_id)
    normalized, duration = validate_segments(composition.project_id, segments)
    number = composition.versions.order_by("-number").values_list("number", flat=True).first() or 0
    version = EditVersion.objects.create(composition=composition, number=number + 1,
                                         segments=normalized, duration_ms=duration)
    return edit_data(version)


def composition_versions(composition_id):
    composition = _get(Composition, composition_id)
    return {"composition": composition_data(composition),
            "versions": [edit_data(x) for x in composition.versions.order_by("-number")[:100]]}


@transaction.atomic
def queue_rendition(edit_id):
    edit = _get(EditVersion, edit_id)
    if Job.objects.filter(state__in=[Job.State.QUEUED, Job.State.RUNNING]).count() >= 20:
        raise MediaError("Job queue is full; try again after current jobs finish")
    profile = {key: settings.PROCESSING[f"preview_{key}"] for key in ("width", "height", "fps")}
    # Canonical output boundaries are exact frame indices at the captured FPS.
    cursor = 0
    timeline = []
    for segment in edit.segments:
        frames = ((segment["end_ms"] - segment["start_ms"]) * profile["fps"] + 999) // 1000
        timeline.append({**segment, "output_start_frame": cursor, "output_end_frame": cursor + frames})
        cursor += frames
    profile.update(timeline=timeline, output_frames=cursor)
    rendition = Rendition.objects.create(edit=edit, profile=profile)
    job = Job.objects.create(kind="composition_preview", rendition=rendition)
    from .jobs import process_job, serialize
    transaction.on_commit(lambda: process_job(str(job.id)))
    return serialize(job)


def render_preview(job):
    """Normalize inputs and concatenate a bounded edit in a single encoding."""
    from .jobs import artifact_dir
    rendition = job.rendition
    profile = rendition.profile
    width, height, fps = [int(profile[k]) for k in ("width", "height", "fps")]
    segments = profile["timeline"]
    sources = [_get(SourceAsset, s["source_id"]) for s in segments]
    has_audio = any(source.has_audio for source in sources)
    target = artifact_dir(job.id)
    target.mkdir(parents=True, exist_ok=True, mode=0o700)
    temp = target / "preview.tmp.mp4"
    args = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-nostdin", "-filter_complex_threads", "1"]
    filters, labels = [], []
    for i, (segment, source) in enumerate(zip(segments, sources)):
        start = f'{segment["start_ms"]/1000:.3f}'
        duration = f'{(segment["end_ms"]-segment["start_ms"])/1000:.3f}'
        count = segment["output_end_frame"] - segment["output_start_frame"]
        output_duration = f"{count/fps:.9f}"
        args.extend([*INPUT_OPTIONS, "-ss", start, "-t", duration, "-threads", "1", "-i", str(source_path(source.id))])
        filters.append(f"[{i}:V:0]trim=duration={duration},setpts=PTS-STARTPTS,"
                       f"scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
                       f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={fps}:start_time=0,"
                       f"tpad=stop_mode=clone:stop_duration={output_duration},trim=end_frame={count},"
                       f"setpts=N/({fps}*TB),format=yuv420p[v{i}]")
        labels.append(f"[v{i}]")
        if has_audio:
            if source.has_audio:
                filters.append(f"[{i}:a:0]atrim=duration={duration},"
                               f"aresample=48000:async=1:first_pts=0,aformat=sample_fmts=fltp:channel_layouts=stereo,"
                               f"apad=whole_dur={output_duration},atrim=duration={output_duration}[a{i}]")
            else:
                filters.append(f"anullsrc=r=48000:cl=stereo,atrim=duration={output_duration},asetpts=PTS-STARTPTS[a{i}]")
            labels.append(f"[a{i}]")
    filters.append("".join(labels) + f"concat=n={len(segments)}:v=1:a={int(has_audio)}[outv]" + ("[outa]" if has_audio else ""))
    args.extend(["-filter_complex", ";".join(filters), "-map", "[outv]", "-c:v", "libx264",
                 "-threads", "1", "-preset", "veryfast", "-pix_fmt", "yuv420p"])
    if has_audio:
        args.extend(["-map", "[outa]", "-c:a", "aac", "-b:a", "96k"])
    else:
        args.append("-an")
    args.extend(["-movflags", "+faststart", str(temp)])
    try:
        subprocess.run(args, check=True, timeout=140, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        if not temp.is_file() or not temp.stat().st_size:
            raise MediaError("Empty rendition")
        actual = subprocess.run(["ffprobe", "-v", "error", *INPUT_OPTIONS, "-select_streams", "v:0",
                                 "-show_entries", "stream=nb_frames", "-of", "csv=p=0", str(temp)],
                                check=True, timeout=15, capture_output=True)
        if int(actual.stdout.strip()) != profile["output_frames"]:
            raise MediaError("Rendition frame count does not match the planned timeline")
        temp.replace(target / "preview.mp4")
    finally:
        temp.unlink(missing_ok=True)
