"""Read-only project and version views for the authenticated web client."""
from collections import defaultdict
from math import ceil

from django.db.models import F, Prefetch

from . import editorial, jobs, media
from .models import AssetAnalysis, Composition, EditVersion, Job, Project


def _timeline(segments):
    """Use the immutable recipe clock, independent of a particular render FPS.

    Internal ramp pieces stay inside their original segment. During a dissolve
    or slide both adjacent segments occupy the overlapping interval.
    """
    cursor = 0
    for segment in segments:
        end = cursor + editorial.segment_duration_ms(segment)
        yield {**segment, "output_start_ms": cursor, "output_end_ms": end}
        cursor = end - segment.get("transition_out", {}).get("duration_ms", 0)


def _available(job):
    if job.state != Job.State.SUCCEEDED or job.artifacts_purged_at:
        return False
    name = "export.mp4" if job.kind == "composition_export" else "preview.mp4"
    path = jobs.artifact_dir(job.id) / name
    try:
        return path.is_file() and path.stat().st_size > 0
    except OSError:
        # An output can disappear between checking the job and reading its file.
        return False


def _clip_times(timeline, fps):
    """Collapse ramp pieces and seek on the actual file's frame boundaries."""
    times = []
    for index, piece in enumerate(timeline or []):
        if not fps or "output_start_frame" not in piece or "output_end_frame" not in piece:
            return []
        clip = piece.get("recipe_segment_index", index)
        start = ceil(1000 * piece["output_start_frame"] / fps)
        end = ceil(1000 * piece["output_end_frame"] / fps)
        if clip == len(times):
            times.append({"output_start_ms": start, "output_end_ms": end})
        elif times and clip == len(times) - 1:
            times[-1]["output_end_ms"] = end
        else:
            return []
    return times


def _review_edits(edits):
    """Batch by version, independent of the Activity page and its job limit."""
    by_edit = defaultdict(list)
    outputs = Job.objects.filter(rendition__edit_id__in=[edit.pk for edit in edits]).annotate(
        edit_id=F("rendition__edit_id"), width=F("rendition__profile__width"),
        height=F("rendition__profile__height"), fps=F("rendition__profile__fps"),
        timeline=F("rendition__profile__timeline")
    ).order_by("-created_at", "-id")
    for job in outputs:
        by_edit[job.edit_id].append({**jobs.status_data(job), "available": _available(job),
                                     "width": job.width, "height": job.height, "fps": job.fps,
                                     "clip_times": _clip_times(job.timeline, job.fps)})
    return [{**media.edit_data(edit, renditions=by_edit[edit.pk]),
             "segments": list(_timeline(edit.segments))} for edit in edits]


def _composition(row, latest):
    return {"id": str(row.id), "project_id": str(row.project_id), "name": row.name,
            "latest_version": latest}


def versions(identifier):
    composition = media._get(Composition, identifier)
    history = _review_edits(list(composition.versions.order_by("-number")))
    return {"composition": _composition(composition, history[0] if history else None),
            "versions": history}


def project_detail(identifier):
    project = media._get(Project, identifier)
    # Slice per parent in SQL so polling a project never loads historical
    # recipes or analysis payloads until a reviewer opens the corresponding item.
    sources = project.sources.order_by("-created_at").prefetch_related(Prefetch(
        "analyses", queryset=AssetAnalysis.objects.select_related("job").order_by("-number")[:1],
        to_attr="latest"))
    compositions = project.compositions.order_by("-created_at").prefetch_related(Prefetch(
        "versions", queryset=EditVersion.objects.order_by("-number")[:1], to_attr="latest"))
    edits = _review_edits([row.latest[0] for row in compositions if row.latest])
    latest = {edit["composition_id"]: edit for edit in edits}
    return {"project": media.project_data(project),
            "sources": [media.source_with_analysis(row, row.latest[0] if row.latest else None)
                        for row in sources],
            "compositions": [_composition(row, latest.get(str(row.id))) for row in compositions]}
