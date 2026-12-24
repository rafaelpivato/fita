import subprocess
import uuid
from datetime import timedelta
from pathlib import Path
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from huey import crontab
from huey.contrib.djhuey import db_task, db_periodic_task
from .models import Job

def serialize(job):
    return {"id": str(job.id), "kind": job.kind, "state": job.state,
            "rendition_id": str(job.rendition_id) if job.rendition_id else None,
            "rendition": {"edit_id": str(job.rendition.edit_id), "profile": job.rendition.profile} if job.rendition_id else None,
            "attempts": job.attempts, "error": job.error, "created_at":job.created_at.isoformat()}

def list_jobs():
    return [serialize(x) for x in Job.objects.select_related("rendition").order_by("-created_at")[:20]]

def create_job():
    job = Job.objects.create()
    transaction.on_commit(lambda: process_job(str(job.id)))
    return serialize(job)

def artifact_dir(identifier):
    return settings.DATA_DIR / "jobs" / str(uuid.UUID(str(identifier)))

def run_demo(identifier):
    target = artifact_dir(identifier)
    target.mkdir(parents=True, exist_ok=True, mode=0o700)
    p = settings.PROCESSING
    video_tmp = target / "preview.tmp.mp4"
    frame_tmp = target / "frame.tmp.png"
    cmd = ["ffmpeg","-hide_banner","-loglevel","error","-y","-f","lavfi","-i",
           f"testsrc2=size={p['preview_width']}x{p['preview_height']}:rate={p['preview_fps']}",
           "-t","1","-an","-c:v","libx264","-threads","1","-pix_fmt","yuv420p","-movflags","+faststart",str(video_tmp)]
    subprocess.run(cmd, check=True, timeout=35, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    subprocess.run(["ffmpeg","-hide_banner","-loglevel","error","-y","-i",str(video_tmp),
                    "-frames:v","1","-threads","1",str(frame_tmp)], check=True, timeout=20,
                   stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    video_tmp.replace(target/"preview.mp4")
    frame_tmp.replace(target/"frame.png")

@db_task()
def process_job(identifier):
    now = timezone.now()
    with transaction.atomic():
        updated = Job.objects.filter(pk=identifier, state=Job.State.QUEUED).update(
            state=Job.State.RUNNING, updated_at=now, attempts=models_f_attempts())
    if not updated:
        return
    try:
        job = Job.objects.select_related("rendition__edit").get(pk=identifier)
        if job.kind == "composition_preview" and job.rendition_id:
            from .media import render_preview
            render_preview(job)
        elif job.kind == "synthetic_smoke":
            run_demo(identifier)
        else:
            raise ValueError("Unsupported job kind")
    except (OSError, subprocess.SubprocessError, ValueError):
        Job.objects.filter(pk=identifier).update(state=Job.State.FAILED,
            error="FFmpeg processing failed; inspect worker health.",updated_at=timezone.now())
        return
    Job.objects.filter(pk=identifier).update(state=Job.State.SUCCEEDED,error="",updated_at=timezone.now())

def models_f_attempts():
    from django.db.models import F
    return F("attempts") + 1

@db_periodic_task(crontab(minute="*/1"))
def reconcile_jobs():
    now = timezone.now()
    stale = Job.objects.filter(state=Job.State.RUNNING,updated_at__lt=now-timedelta(minutes=3))
    stale.filter(attempts__gte=3).update(state=Job.State.FAILED,error="Interrupted repeatedly",updated_at=now)
    stale.filter(attempts__lt=3).update(state=Job.State.QUEUED,updated_at=now)
    for identifier in Job.objects.filter(state=Job.State.QUEUED).values_list("pk",flat=True)[:20]:
        process_job(str(identifier))
