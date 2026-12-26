"""Local, explicit, versioned analysis of owner-authorized audio originals."""
import shutil
from django.conf import settings
from django.db import transaction
from . import analysis, execution, intelligence, media, music
from .models import Job, MusicAnalysis, MusicAsset

MAX_ANALYZED_MS = 300000


def summary(row):
    data = row.result if row.job.state==Job.State.SUCCEEDED else {}
    return {"id":str(row.id),"music_id":str(row.music_id),"number":row.number,"job_id":str(row.job.id),
            "state":row.job.state,"stage":row.job.stage,"progress":row.job.progress,"error":row.job.error,
            "profile":row.profile,"tempo_bpm":data.get("tempo_bpm"),"tempo_status":data.get("tempo_status"),
            "detector":data.get("detector"),"beat_count":len(data.get("beats_ms",[])),"onset_count":len(data.get("onsets_ms",[])),
            "analyzed_ms":data.get("analyzed_ms"),"partial":data.get("partial")}


@transaction.atomic
def queue(music_id, *, initial=False):
    asset = media._get(MusicAsset,music_id)
    row = asset.analyses.order_by("-number").first()
    if row and (initial or row.job.state in (Job.State.QUEUED,Job.State.RUNNING)):
        return summary(row)
    if Job.objects.filter(state__in=(Job.State.QUEUED,Job.State.RUNNING)).count()>=20:
        if initial:
            return None
        raise media.MediaError("Job queue is full")
    row=MusicAnalysis.objects.create(music=asset,number=row.number+1 if row else 1,
        profile={"version":intelligence.VERSION,"sample_rate":22050,"max_ms":MAX_ANALYZED_MS,"timeout":settings.DETECTOR_TIMEOUT})
    job=Job.objects.create(kind="music_analysis",music_analysis=row)
    from .jobs import process_job
    transaction.on_commit(lambda:process_job(str(job.id)),robust=True)
    return summary(row)


def inspect(music_id):
    asset=media._get(MusicAsset,music_id)
    return {"music":music.data(asset),"versions":[summary(r) for r in asset.analyses.select_related("job").order_by("-number")[:20]]}


def latest_success(asset):
    return asset.analyses.filter(job__state=Job.State.SUCCEEDED,profile__version=intelligence.VERSION).order_by("-number").first()


def read(analysis_id, offset=0, limit=100):
    row=media._get(MusicAnalysis,analysis_id)
    if row.job.state!=Job.State.SUCCEEDED:
        raise analysis.AnalysisError("Music analysis has not completed")
    if type(offset) is not int or not 0<=offset<=10000 or type(limit) is not int or not 1<=limit<=100:
        raise analysis.AnalysisError("Use offset 0–10000 and limit 1–100")
    beats,onsets=row.result["beats_ms"],row.result["onsets_ms"]
    return {**summary(row),"offset":offset,"beats_ms":beats[offset:offset+limit],"onsets_ms":onsets[offset:offset+limit],
            "next_offset":offset+limit if offset+limit<max(len(beats),len(onsets)) else None}


def render(job):
    from .jobs import artifact_dir
    row=job.music_analysis
    p=row.profile
    duration=min(row.music.duration_ms,p["max_ms"])
    staging=artifact_dir(job.id).with_name(str(job.id)+".tmp")
    staging.mkdir(parents=True,mode=0o700)
    audio=staging/"music.wav"
    try:
        analysis.run_ffmpeg([*music.AUDIO_INPUT,"-i",str(music.path(row.music_id)),"-map","0:a:0","-vn","-t",str(duration/1000),
                             "-ac","1","-ar",str(p["sample_rate"]),"-c:a","pcm_s16le",str(audio)],
                            p["timeout"],("decoding_music",5,35,duration/1000))
        result=intelligence.subprocess_result("music",staging,{"audio":str(audio),"duration_ms":duration,"cache_dir":str(settings.DATA_DIR/"models"/"analysis-cache")},
                                              p["timeout"],("estimating_beats",35,95,None))
        result.update(analyzed_ms=duration,partial=duration<row.music.duration_ms)
        execution.checkpoint("publishing",97)
        row.result=result
        row.save(update_fields=["result"])
    finally:
        shutil.rmtree(staging,ignore_errors=True)
