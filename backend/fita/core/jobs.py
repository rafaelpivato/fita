"""Durable jobs, cooperative cancellation and bounded recovery."""
import logging
import shutil
import subprocess
import uuid
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import Case, F, IntegerField, Q, Value, When
from django.utils import timezone
from huey import crontab
from huey.contrib.djhuey import db_task, db_periodic_task

from . import configuration, execution
from .models import Job

logger = logging.getLogger(__name__)
ACTIVE = (Job.State.QUEUED, Job.State.RUNNING)
TERMINAL = (Job.State.SUCCEEDED, Job.State.FAILED, Job.State.CANCELLED)


def status_data(job):
    """Status shared by the activity list and the compact project review."""
    return {"id": str(job.id), "kind": job.kind, "state": job.state,
            "error": job.error, "created_at": job.created_at.isoformat(),
            "progress": 100 if job.state == Job.State.SUCCEEDED else job.progress,
            "stage": job.stage, "cancel_requested": job.cancel_requested,
            "artifacts_purged": job.artifacts_purged_at is not None}


def serialize(job):
    edit = job.rendition.edit if job.rendition_id else None
    project_id = (str(edit.composition.project_id) if edit else
                  str(job.analysis.source.project_id) if job.analysis_id else None)
    return {**status_data(job), "project_id": project_id,
            "analysis_id": str(job.analysis_id) if job.analysis_id else None,
            "source_id": str(job.analysis.source_id) if job.analysis_id else None,
            "source_name": job.analysis.source.name if job.analysis_id else None,
            "music_analysis_id": str(job.music_analysis_id) if job.music_analysis_id else None,
            "music_id": str(job.music_analysis.music_id) if job.music_analysis_id else None,
            "rendition_id": str(job.rendition_id) if job.rendition_id else None,
            "rendition": {"edit_id": str(edit.id), "profile": job.rendition.profile,
                          "version": edit.number, "project_id": project_id,
                          "composition_id": str(edit.composition_id),
                          "composition_name": edit.composition.name} if edit else None,
            "profile": job.analysis.profile if job.analysis_id else job.rendition.profile if job.rendition_id else job.music_analysis.profile if job.music_analysis_id else job.profile,
            "attempts": job.attempts,
            "started_at":job.started_at.isoformat() if job.started_at else None,
            "finished_at":job.finished_at.isoformat() if job.finished_at else None,
            "heartbeat_at":job.heartbeat_at.isoformat() if job.heartbeat_at else None}


def _lookup(identifier):
    from .media import _get
    return _get(Job, identifier)


def get_job(identifier):
    return serialize(_lookup(identifier))


def list_jobs(offset=0, limit=20):
    from .media import MediaError
    if type(offset) is not int or type(limit) is not int or not 0 <= offset <= 10000 or not 1 <= limit <= 50:
        raise MediaError("Use offset 0–10000 and limit 1–50")
    rows = Job.objects.select_related("rendition__edit__composition", "analysis__source", "music_analysis__music").defer(
        "rendition__edit__segments", "rendition__edit__audio", "rendition__edit__video",
        "rendition__edit__audio_processing", "analysis__result", "music_analysis__result"
    ).annotate(
        priority=Case(When(state__in=ACTIVE, then=Value(0)), default=Value(1), output_field=IntegerField())
    ).order_by("priority","-created_at","id")
    return [serialize(x) for x in rows[offset:offset+limit]]


@transaction.atomic
def create_job():
    from .media import MediaError
    if Job.objects.filter(state__in=ACTIVE).count() >= 20:
        raise MediaError("Job queue is full")
    job = Job.objects.create(profile=configuration.processing())
    transaction.on_commit(lambda: process_job(str(job.id)), robust=True)
    return serialize(job)


def artifact_dir(identifier):
    return settings.DATA_DIR / "jobs" / str(uuid.UUID(str(identifier)))


@transaction.atomic
def cancel(identifier):
    from .media import MediaError
    job = _lookup(identifier)
    now = timezone.now()
    if job.state == Job.State.QUEUED:
        Job.objects.filter(pk=job.pk, state=Job.State.QUEUED).update(
            state=Job.State.CANCELLED, stage="cancelled", cancel_requested=True,
            finished_at=now, updated_at=now)
    elif job.state == Job.State.RUNNING:
        Job.objects.filter(pk=job.pk, state=Job.State.RUNNING).update(cancel_requested=True,updated_at=now)
    elif job.state != Job.State.CANCELLED:
        raise MediaError("Only queued or running jobs may be cancelled")
    return get_job(identifier)


@transaction.atomic
def retry(identifier):
    from .media import MediaError
    job = _lookup(identifier)
    if job.state not in (Job.State.FAILED, Job.State.CANCELLED):
        raise MediaError("Only failed or cancelled jobs can be retried")
    if Job.objects.filter(state__in=ACTIVE).count() >= 20:
        raise MediaError("Job queue is full")
    # Same job, same captured profile, no successful version is overwritten.
    Job.objects.filter(pk=job.pk).update(state=Job.State.QUEUED, stage="queued", progress=0,
        cancel_requested=False, run_token="", heartbeat_at=None, started_at=None,
        finished_at=None, error="", artifacts_purged_at=None, updated_at=timezone.now())
    transaction.on_commit(lambda: process_job(str(job.id)), robust=True)
    return get_job(identifier)


def _remove_artifacts(identifier):
    final = artifact_dir(identifier)
    for path in (final, final.with_name(final.name+".tmp")):
        if path.is_symlink():
            path.unlink()
        elif path.exists():
            shutil.rmtree(path)


@transaction.atomic
def purge(identifier):
    """Explicit cleanup of generated outputs only. Original media is never removed."""
    from .media import MediaError
    job = _lookup(identifier)
    if job.state not in TERMINAL:
        raise MediaError("Cancel or wait for the job before removing artifacts")
    if job.kind == "source_analysis" and job.state == Job.State.SUCCEEDED:
        raise MediaError("Completed analysis artifacts are retained to preserve frame references")
    try:
        _remove_artifacts(job.id)
    except OSError:
        raise MediaError("Could not completely remove generated artifacts; retry cleanup") from None
    Job.objects.filter(pk=job.pk).update(artifacts_purged_at=timezone.now(),updated_at=timezone.now())
    return get_job(identifier)


def run_demo(identifier, profile):
    target = artifact_dir(identifier)
    target.mkdir(parents=True, exist_ok=True, mode=0o700)
    p = profile
    video_tmp = target / "preview.tmp.mp4"
    frame_tmp = target / "frame.tmp.png"
    cmd = ["ffmpeg","-hide_banner","-loglevel","error","-y","-f","lavfi","-i",
           f"testsrc2=size={p['preview_width']}x{p['preview_height']}:rate={p['preview_fps']}",
           "-t","1","-an","-c:v","libx264","-threads","1","-pix_fmt","yuv420p","-movflags","+faststart",str(video_tmp)]
    execution.run(cmd, check=True, timeout=90, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                  progress=("rendering", 5, 85, 1))
    execution.run(["ffmpeg","-hide_banner","-loglevel","error","-y","-i",str(video_tmp),
                   "-frames:v","1","-threads","1",str(frame_tmp)], check=True, timeout=30,
                  stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, progress=("extracting_frame",85,95,None))
    execution.checkpoint("publishing", 96)
    video_tmp.replace(target/"preview.mp4")
    frame_tmp.replace(target/"frame.png")


@db_task()
def process_job(identifier):
    now = timezone.now()
    token = str(uuid.uuid4())
    with transaction.atomic():
        updated = Job.objects.filter(pk=identifier, state=Job.State.QUEUED,cancel_requested=False).update(
            state=Job.State.RUNNING, stage="preparing", progress=1, run_token=token,
            heartbeat_at=now, started_at=now, updated_at=now, attempts=F("attempts")+1)
    if not updated:
        return
    terminal = Job.State.SUCCEEDED
    error = ""
    try:
        with execution.attempt(identifier,token):
            execution.checkpoint("preparing", 2)
            # Remove only incomplete artifacts left by the same unsuccessful job.
            _remove_artifacts(identifier)
            job = Job.objects.select_related("rendition__edit", "analysis__source", "music_analysis__music").get(pk=identifier)
            if job.kind in ("composition_preview", "composition_export") and job.rendition_id:
                from .media import render_preview
                render_preview(job)
            elif job.kind == "source_analysis" and job.analysis_id:
                from .analysis import render_analysis
                render_analysis(job)
            elif job.kind == "music_analysis" and job.music_analysis_id:
                from .music_analysis import render
                render(job)
            elif job.kind == "synthetic_smoke":
                run_demo(identifier, job.profile or configuration.processing())
            else:
                raise ValueError("Unsupported job kind")
            execution.checkpoint("publishing", 99)
    except execution.Cancelled:
        terminal = Job.State.CANCELLED
    except Exception as exc:
        from .analysis import AnalysisError
        from .media import MediaError
        terminal = Job.State.FAILED
        stage = Job.objects.filter(pk=identifier,run_token=token).values_list("stage",flat=True).first() or "processing"
        if isinstance(exc,(AnalysisError,MediaError)):
            error = str(exc)[:200]
        elif isinstance(exc,subprocess.TimeoutExpired):
            error = f"{stage}: timed out. Try a smaller profile or shorter input."
        elif isinstance(exc,subprocess.CalledProcessError):
            error = f"{stage}: media process exited with code {exc.returncode}. Check input/profile and retry."
        elif isinstance(exc,OSError):
            error = f"{stage}: storage or process error. Check free space and worker health."
        else:
            error = f"{stage}: {type(exc).__name__}. Inspect worker health."
        logger.warning("Job %s failed at %s: %s",identifier,stage,type(exc).__name__)
    with transaction.atomic():
        row = Job.objects.filter(pk=identifier,run_token=token,state=Job.State.RUNNING).first()
        if not row:
            return  # Never let a stale attempt overwrite another attempt.
        if row.cancel_requested:
            terminal,error=Job.State.CANCELLED,""
        if terminal != Job.State.SUCCEEDED:
            try:
                _remove_artifacts(identifier)
            except OSError:
                pass
        now=timezone.now()
        Job.objects.filter(pk=identifier,run_token=token,state=Job.State.RUNNING).update(
            state=terminal,stage=terminal, progress=100 if terminal==Job.State.SUCCEEDED else row.progress,
            error=error, finished_at=now, updated_at=now, heartbeat_at=now, run_token="")


@db_periodic_task(crontab(minute="*/1"))
def reconcile_jobs():
    from .analysis import backfill_sources
    now = timezone.now()
    deadline = now-timedelta(seconds=90)
    with transaction.atomic():
        stale = Job.objects.filter(state=Job.State.RUNNING).filter(
            Q(heartbeat_at__lt=deadline) | Q(heartbeat_at__isnull=True,updated_at__lt=deadline))
        stale.filter(cancel_requested=True).update(state=Job.State.CANCELLED,stage="cancelled",
            run_token="",finished_at=now,updated_at=now)
        stale.filter(cancel_requested=False,attempts__gte=3).update(state=Job.State.FAILED,stage="failed",
            run_token="",error="Interrupted repeatedly; retry explicitly",finished_at=now,updated_at=now)
        stale.filter(cancel_requested=False,attempts__lt=3).update(state=Job.State.QUEUED,stage="recovering",
            run_token="",progress=0,heartbeat_at=None,started_at=None,finished_at=None,updated_at=now)
    backfill_sources()
    for identifier in Job.objects.filter(state=Job.State.QUEUED).values_list("pk",flat=True)[:20]:
        process_job(str(identifier))
