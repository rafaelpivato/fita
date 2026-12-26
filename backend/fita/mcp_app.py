"""OAuth using Django accounts + MCP endpoint. No arbitrary file/command access."""
import os
import re
from contextlib import asynccontextmanager
from contextvars import ContextVar
from html import escape
from urllib.parse import urlencode
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "fita.settings")
import django
django.setup()

from asgiref.sync import sync_to_async
from django.conf import settings
from mcp.server.fastmcp import FastMCP, Image
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.routing import Route, Mount
from fita.core import jobs, security, media, analysis, editorial, music, catalog, configuration, storage, intelligence, music_analysis, cleanup, delivery
from typing_extensions import TypedDict, NotRequired
from pydantic import StrictInt, StrictStr, StrictFloat, StrictBool
from fita.core.models import Job

HOST = re.compile(r"^[a-z0-9](?:[a-z0-9.-]{0,251})\.ts\.net$")
PREFIX = "/fita/mcp"
CLIENT, REDIRECT = security.CLIENT, security.REDIRECT
# Stateless JSON Streamable HTTP. The outer gate enforces host/origin and
# access tokens before SDK transport processing. DevStack strips untrusted
# forwarding headers and does not publish this container's port.
mcp = FastMCP(
    "Fita", instructions=(
        "Fita M10. You are the editor. Use the local evidence to interpret the user's request. "
        "For follow-up edits, call list_edit_versions on the same composition and revise_composition "
        "with the latest edit ID as base_edit_id. Preserve unchanged settings. If the base changed, "
        "read the latest version again and reconcile the request before retrying. "
        "Use create_composition only for a distinct new composition. "
        "Share the exact version's review_url for private web review. A link does not imply render completion. "
        "Create/revise immutable compositions with speed, freeze, stepped speed_ramp, transition_out, independent audio.dialogue, video aspect ratio/fit, crop/focus, color, caption styles and timed overlays. Use suggest_source_focus for local static framing suggestions; no subject tracking. Use inspect_source_audio, suggest_audio_treatment and inspect_audio_mix for local audio treatment and speech-aware ducking; use audio.treatment and audio.ducking in create/revise recipes, with optional per-segment audio_treatment. One preview, no approval A/B. Older sources may require reanalysis. Also use local source motion, face/pose-change, framing, blur and acoustic peak evidence; request versioned reanalysis of older videos; list project highlights, inspect music beats and suggest read-only highlight montages. Scores are heuristic, not emotion or semantic labels. manage collections and projects, reuse source originals by reference, set analysis/preview/export profiles, inspect job progress, cancel/retry interrupted jobs and explicitly purge generated outputs; inspect storage. inspect collections/projects, automatic source analysis, transcripts, scenes, silence intervals and timestamped frames; propose silence cuts and captions, create/revise immutable recipes with fades and centered zoom, preview and explicitly export. Search the bundled music catalog and local music library, inspect provenance, import a bundled track only after explicit owner approval, and mix one or multiple sequential background tracks with per-segment source gain and background gain keyframes for speech-aware volume ramps. Upload authorized audio only through the private web UI. Never fetch media from remote URLs. Upload original media through the private web UI. Synthetic smoke tools remain available. For destructive media cleanup, use list_cleanup_candidates or inspect collections/projects, preview_media_cleanup with explicit IDs, show the owner the impact and blockers, then apply_media_cleanup with the same selection, revision and explicit owner confirmation. Never delete shared or referenced media or assume a preview is permission. Use inspect_speech_delivery on completed transcripts for timestamped candidate takes, repetitions, pauses and possible filler tokens; these are local heuristics, not sentiment or speaker-confidence scores. Set a project transcription_language via create_project or update_project (auto by default). Use retry_source_analysis with language=pt, en or auto for a per-video override, or language=project to resume inheritance. Prior analyses remain immutable. Never infer completion from a queue receipt."
    ),
    streamable_http_path="/", stateless_http=True, json_response=True,
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
)

# The private web port and prefix are defined in .devstack/project.toml.
# Keep the origin request-local. Calls outside DevStack get a relative path.
_review_origin = ContextVar("review_origin", default="")


def _review_url(project_id, composition_id, number):
    return (f"{_review_origin.get()}/fita/web/#/projects/{project_id}"
            f"/compositions/{composition_id}/versions/{number}")


def _edit_link(edit):
    if edit:
        edit["review_url"] = _review_url(edit["project_id"], edit["composition_id"], edit["number"])
    return edit


def _job_link(job):
    rendition = job.get("rendition")
    if rendition:
        job["review_url"] = _review_url(
            rendition["project_id"], rendition["composition_id"], rendition["version"]
        )
    return job


@mcp.tool()
async def fita_status() -> dict:
    """Check the current milestone, processing profile and recent worker jobs (read only)."""
    return {"milestone": "M10", "processing": await sync_to_async(configuration.processing)(),
            "jobs": await list_jobs()}

@mcp.tool()
async def queue_smoke_job() -> dict:
    """Queue a one-second silent synthetic FFmpeg test video; returns a job receipt, not completion."""
    return await sync_to_async(jobs.create_job)()

@mcp.tool()
async def list_jobs(offset: StrictInt = 0, limit: StrictInt = 20) -> list[dict]:
    """List active jobs first, then recent completed jobs; page by offset, limit 1–50."""
    return [_job_link(job) for job in await sync_to_async(jobs.list_jobs)(offset, limit)]


class ProcessingPatch(TypedDict, total=False):
    analysis_width: StrictInt
    analysis_height: StrictInt
    analysis_fps: StrictInt
    analysis_detector_max_side: StrictInt
    analysis_detector_fps: StrictInt
    analysis_landmark_fps: StrictInt
    preview_width: StrictInt
    preview_height: StrictInt
    preview_fps: StrictInt
    export_width: StrictInt
    export_height: StrictInt
    export_fps: StrictInt


@mcp.tool()
async def get_processing_profiles() -> dict:
    """Read global defaults for future analysis, preview and export jobs."""
    return await sync_to_async(configuration.processing)()


@mcp.tool()
async def update_processing_profiles(values: ProcessingPatch) -> dict:
    """Persist a partial profile patch for future jobs. Existing jobs keep their captured profile. Even width/height; analysis up to HD, preview/export up to full HD; analysis 1–15 fps, preview/export 1–30."""
    return await sync_to_async(configuration.update)(values)


@mcp.tool()
async def reset_processing_profiles() -> dict:
    """Restore deployment defaults for future jobs; existing jobs are unchanged."""
    return await sync_to_async(configuration.reset)()


@mcp.tool()
async def rename_collection(collection_id: str, name: str) -> dict:
    """Rename a collection without changing media or project IDs."""
    return await sync_to_async(media.rename_collection)(collection_id,name)


@mcp.tool()
async def update_project(project_id: str, name: str | None = None, collection_id: str | None = None,
                         transcription_language: StrictStr | None = None) -> dict:
    """Rename, move, or set a project's transcription language (auto, pt/pt-BR, en). Language updates apply to new analyses following the project default; existing analyses and per-video overrides remain unchanged."""
    return await sync_to_async(media.update_project)(project_id, name, collection_id, transcription_language)


@mcp.tool()
async def reuse_source(project_id: str, source_id: str) -> dict:
    """Reference an existing original in another project, retaining its hash and queuing independent analysis. Idempotent for a project and original."""
    return await sync_to_async(media.reuse_source)(project_id,source_id)


@mcp.tool()
async def get_job(job_id: str) -> dict:
    """Inspect one job, including current stage, progress, error and captured rendition profile."""
    return _job_link(await sync_to_async(jobs.get_job)(job_id))


@mcp.tool()
async def cancel_job(job_id: str) -> dict:
    """Cancel a queued job or request cancellation of an active media subprocess. Poll until cancelled."""
    return _job_link(await sync_to_async(jobs.cancel)(job_id))


@mcp.tool()
async def retry_job(job_id: str) -> dict:
    """Retry a failed or cancelled job with its original immutable processing profile."""
    return _job_link(await sync_to_async(jobs.retry)(job_id))


@mcp.tool()
async def purge_job_artifacts(job_id: str, confirm: StrictBool = False) -> dict:
    """Remove generated artifacts of a terminal job only, preserving original media, analysis frame references, recipes and history. Explicit confirmation required."""
    if not confirm:
        raise ValueError("Explicit confirmation required")
    return _job_link(await sync_to_async(jobs.purge)(job_id))


class CleanupSelection(TypedDict, total=False):
    collection_ids: list[StrictStr]
    project_ids: list[StrictStr]
    source_ids: list[StrictStr]
    music_ids: list[StrictStr]
    job_ids: list[StrictStr]
    pending_ids: list[StrictStr]


@mcp.tool()
async def list_cleanup_candidates(kind: str, offset: StrictInt = 0, limit: StrictInt = 50) -> dict:
    """Read-only candidates: jobs (terminal generated outputs), sources (unused), music (unused), or pending (retryable filesystem cleanup). Rendered successful outputs are not automatically obsolete. Page with next_offset."""
    return await sync_to_async(cleanup.candidates)(kind, offset, limit)


@mcp.tool()
async def preview_media_cleanup(selection: CleanupSelection) -> dict:
    """Read-only preview of explicit collection/project/source/music/job/pending IDs. Collections and projects include their contained edits, analyses and jobs. Originals reused by surviving projects, retained edit references and active jobs block deletion. Job-only cleanup preserves recipes and history. Report estimates, affected IDs, blockers and revision to the owner before requesting confirmation."""
    return await sync_to_async(cleanup.preview)(selection)


@mcp.tool()
async def apply_media_cleanup(selection: CleanupSelection, revision: StrictStr, confirm: StrictBool = False) -> dict:
    """Permanently apply the exact reviewed cleanup selection after explicit owner confirmation. Revalidates revision and blockers. A partial receipt lists failed purges and durable pending cleanup IDs; preview those again to retry. Never call without the owner's confirmation."""
    return await sync_to_async(cleanup.apply)(selection, revision, confirm)


@mcp.tool()
async def storage_report() -> dict:
    """Report original/media references, music, artifacts, model cache and free disk bytes."""
    return await sync_to_async(storage.report)()

@mcp.tool()
async def get_demo_frame(job_id: str) -> Image:
    """Return the first frame (timestamp 0 ms) of a completed synthetic smoke job as image content."""
    try:
        target=jobs.artifact_dir(job_id)/"frame.png"
        succeeded=await Job.objects.filter(pk=job_id,state=Job.State.SUCCEEDED,kind="synthetic_smoke",artifacts_purged_at__isnull=True).aexists()
    except (ValueError, django.core.exceptions.ValidationError):
        raise ValueError("Invalid job ID") from None
    if not succeeded or not target.is_file():
        raise ValueError("Job has not produced a frame")
    return Image(path=target,format="png")


class CaptionStyle(TypedDict,total=False):
    position: StrictStr
    size_pct: StrictFloat
    color: StrictStr
    outline_color: StrictStr
    outline_width: StrictFloat
    bold: StrictBool
    highlight_color: StrictStr
    animation: StrictStr


class WordTiming(TypedDict):
    index: StrictInt
    start_ms: StrictInt
    end_ms: StrictInt


class Caption(TypedDict):
    start_ms: StrictInt
    end_ms: StrictInt
    text: StrictStr
    style: NotRequired[CaptionStyle]
    emphasis: NotRequired[list[StrictInt]]
    word_timings: NotRequired[list[WordTiming]]


class AudioTreatment(TypedDict):
    denoise: NotRequired[StrictStr]
    normalize: NotRequired[StrictBool]
    compress: NotRequired[StrictBool]


class Ducking(TypedDict):
    enabled: NotRequired[StrictBool]
    depth_db: NotRequired[StrictFloat]
    attack_ms: NotRequired[StrictInt]
    release_ms: NotRequired[StrictInt]


class SpeedRamp(TypedDict):
    start: StrictFloat
    end: StrictFloat
    steps: NotRequired[StrictInt]


class Crop(TypedDict):
    x: StrictFloat
    y: StrictFloat
    width: StrictFloat
    height: StrictFloat


class Focus(TypedDict):
    x: StrictFloat
    y: StrictFloat


class ColorCorrection(TypedDict,total=False):
    brightness: StrictFloat
    exposure: StrictFloat
    contrast: StrictFloat
    saturation: StrictFloat
    temperature: StrictFloat
    sharpness: StrictFloat
    monochrome: StrictBool


class Transition(TypedDict):
    type: StrictStr
    duration_ms: StrictInt


class Segment(TypedDict):
    source_id: StrictStr
    start_ms: StrictInt
    end_ms: StrictInt
    analysis_id: NotRequired[StrictStr]
    fade_in_ms: NotRequired[StrictInt]
    fade_out_ms: NotRequired[StrictInt]
    audio_fade_in_ms: NotRequired[StrictInt]
    audio_fade_out_ms: NotRequired[StrictInt]
    transition_out: NotRequired[Transition]
    zoom_start: NotRequired[StrictFloat]
    zoom_end: NotRequired[StrictFloat]
    speed: NotRequired[StrictFloat]
    speed_ramp: NotRequired[SpeedRamp]
    crop: NotRequired[Crop]
    focus: NotRequired[Focus]
    color: NotRequired[ColorCorrection]
    freeze_ms: NotRequired[StrictInt]
    captions: NotRequired[list[Caption]]
    source_gain_db: NotRequired[StrictFloat]
    audio_treatment: NotRequired[AudioTreatment]


@mcp.tool()
async def suggest_editorial_edit(project_id: str, source_ids: list[StrictStr],
                                 remove_silence: StrictBool = True, include_captions: StrictBool = True,
                                 min_silence_ms: StrictInt = 500, keep_silence_ms: StrictInt = 150) -> dict:
    """Propose ordered original-source cuts and transcript captions from completed analysis. Read only; review and pass segments to create/revise_composition."""
    return await sync_to_async(editorial.suggest)(project_id, source_ids, remove_silence, include_captions,
                                                 min_silence_ms, keep_silence_ms)


@mcp.tool()
async def export_composition(edit_id: str) -> dict:
    """Explicitly queue final MP4 export of an exact immutable edit version, using the export profile. Poll jobs for completion."""
    return _job_link(await sync_to_async(media.queue_rendition)(edit_id, "export"))


@mcp.tool()
async def list_edit_renditions(edit_id: str) -> list[dict]:
    """List preview/export states and exact output-frame mappings for one version."""
    return [_job_link(job) for job in await sync_to_async(media.edit_renditions)(edit_id)]


@mcp.tool()
async def list_collections() -> list[dict]:
    """List the most recent shared workspace collections."""
    return await sync_to_async(media.collections)()


@mcp.tool()
async def create_collection(name: str) -> dict:
    """Create a collection for projects."""
    return await sync_to_async(media.create_collection)(name)


@mcp.tool()
async def list_projects() -> list[dict]:
    """List projects, collection IDs and the project transcription language settings."""
    return await sync_to_async(media.projects)()


@mcp.tool()
async def create_project(collection_id: str, name: str, transcription_language: StrictStr = "auto") -> dict:
    """Create a project with a default transcription language (auto, pt/pt-BR, en)."""
    return await sync_to_async(media.create_project)(collection_id, name, transcription_language)


@mcp.tool()
async def inspect_project(project_id: str) -> dict:
    """Inspect uploaded source IDs, original durations and composition versions for a project."""
    detail = await sync_to_async(media.project_detail)(project_id)
    for composition in detail["compositions"]:
        _edit_link(composition["latest_version"])
    return detail


class GainKeyframe(TypedDict):
    time_ms: StrictInt
    gain_db: StrictFloat


class BackgroundTrack(TypedDict):
    music_id: StrictStr
    start_ms: NotRequired[StrictInt]
    end_ms: NotRequired[StrictInt]
    output_start_ms: NotRequired[StrictInt]
    output_end_ms: NotRequired[StrictInt]
    gain_db: NotRequired[StrictFloat]
    gain_keyframes: NotRequired[list[GainKeyframe]]
    fade_in_ms: NotRequired[StrictInt]
    fade_out_ms: NotRequired[StrictInt]
    loop: NotRequired[StrictBool]


class DialogueCue(TypedDict):
    source_id: StrictStr
    start_ms: StrictInt
    end_ms: StrictInt
    output_start_ms: StrictInt
    analysis_id: NotRequired[StrictStr]
    source_gain_db: NotRequired[StrictFloat]
    fade_in_ms: NotRequired[StrictInt]
    fade_out_ms: NotRequired[StrictInt]
    audio_treatment: NotRequired[AudioTreatment]


class VideoRecipe(TypedDict,total=False):
    aspect_ratio: StrictStr
    fit: StrictStr
    caption_style: CaptionStyle
    overlays: list[Caption]


class AudioRecipe(TypedDict):
    dialogue: NotRequired[list[DialogueCue]]
    source_gain_db: NotRequired[StrictFloat]
    background: NotRequired[BackgroundTrack]
    backgrounds: NotRequired[list[BackgroundTrack]]
    treatment: NotRequired[AudioTreatment]
    ducking: NotRequired[Ducking]


@mcp.tool()
async def list_music_library(query: str = "", mood: str = "") -> list[dict]:
    """Search owner-authorized reusable audio by name, mood, tags or provenance. Read only."""
    return await sync_to_async(music.library)(query, mood)


@mcp.tool()
async def list_music_catalog(query: str = "", mood: str = "") -> list[dict]:
    """Search prebundled original instrumental tracks, their provenance, permitted uses and imported IDs. Read only. Never fetch remote music."""
    return await sync_to_async(catalog.listing)(query, mood)


@mcp.tool()
async def import_catalog_track(catalog_id: str, authorized: StrictBool) -> dict:
    """Import the selected bundled track into the reusable library after explicit owner permission (authorized=true). Idempotent; no project assignment."""
    return await sync_to_async(catalog.import_track)(catalog_id, authorized)


@mcp.tool()
async def inspect_music_asset(music_id: str) -> dict:
    """Inspect one library asset's duration, format and original hash."""
    return await sync_to_async(music.inspect)(music_id)


@mcp.tool()
async def create_composition(project_id: str, name: str, segments: list[Segment], audio: AudioRecipe | None = None, video: VideoRecipe | None = None) -> dict:
    """Start a distinct new composition. For changes to an existing cut, use revise_composition.
    Create an immutable version 1 from ordered source segments; start_ms inclusive, end_ms exclusive. Optional speed (0.5–2.0, pitch-preserving audio tempo) OR speed_ramp {start,end,steps: 2–8}, a bounded stepped approximation with each piece at least 250 source ms; no simultaneous fades/zoom on the ramp, freeze_ms (0–10000 output ms holding the final frame with silent original audio), fade_in_ms/fade_out_ms (output milliseconds to/from black and audio silence), independent audio_fade_in_ms/audio_fade_out_ms overrides, transition_out {type: dissolve/slide_left/slide_right, duration_ms: 100–2000} overlaps the next clip and shortens total duration; linked audio crossfades, independent dialogue remains on its absolute output clock; no transition on final clip or involving a ramp, zoom_start/zoom_end (1–2 centered), captions (plain text with original-source timestamps), analysis_id, and per-segment source_gain_db (-60 to +12, overrides global gain). Optional audio.dialogue: up to 16 ordered original-audio cues (source_id, source start_ms/end_ms, output_start_ms, optional analysis_id, source_gain_db, fades and audio_treatment); replaces all linked video audio, gaps silent, [] disables original audio entirely. Use for narration across B-roll/J-L cuts. Optional audio: source_gain_db (-60 to +12, default 0); background with authorized music_id, original start_ms/end_ms, edited output_start_ms/output_end_ms, gain_db (default -18), optional gain_keyframes [{time_ms,gain_db}] (1–32 increasing, first time 0, track playback-relative milliseconds, smooth dB ramps overriding fixed gain), fades in ms, and loop (default false). Alternatively use backgrounds (1–8 tracks, explicit output_start_ms/output_end_ms, ordered non-overlapping intervals, gaps allowed); never provide both. Optional M8 audio.treatment {denoise: auto/off/light/medium/strong, normalize: bool, compress: bool}; an empty treatment object enables conservative auto denoise and normalization. Override per segment with audio_treatment. Optional audio.ducking {enabled, depth_db, attack_ms, release_ms} lowers music only in locally estimated speech intervals. Omit treatment/ducking to preserve legacy behavior; inspect M8 evidence and request reanalysis if missing. Optional video: aspect_ratio 9:16/16:9/1:1/4:5, fit contain/cover, caption_style and output-timed overlays. Segment crop and focus use normalized coordinates; color accepts brightness, exposure, contrast, saturation, temperature, sharpness, monochrome. Captions and overlays accept style and emphasis (zero-based word indices) and explicit word_timings (index,start_ms,end_ms) in the caption's time clock; no inferred word timing, timed emphasis takes precedence over fade animation. Call suggest_source_focus for local static framing evidence. No automatic A/B approval."""
    return _edit_link(await sync_to_async(media.create_composition)(project_id, name, segments, audio, video))


@mcp.tool()
async def revise_composition(composition_id: str, segments: list[Segment], audio: AudioRecipe | None = None,
                             video: VideoRecipe | None = None, base_edit_id: str | None = None) -> dict:
    """Use for follow-up requests. Create a new immutable version in the same composition.
    Pass the latest edit ID from list_edit_versions as base_edit_id to reject stale changes.
    Supply the complete ordered segment list including unchanged clips. Segments support all M9 options and audio.dialogue exactly as in create_composition. Omit audio to preserve the latest audio recipe; pass {} to remove the background and reset global source gain. Segment source_gain_db overrides global; background gain_keyframes ramp smoothly in playback-relative milliseconds. Use background or backgrounds (1–8 ordered tracks with explicit non-overlapping output intervals). Omit video to preserve the latest video recipe; pass {} to reset it. A supplied audio recipe replaces the previous one and is validated against the new duration. M8 treatment and ducking are frozen against completed local analysis for this new version; no approval step."""
    edit = await sync_to_async(media.revise_composition)(
        composition_id, segments, audio, video, base_edit_id=base_edit_id
    )
    return _edit_link(edit)


@mcp.tool()
async def suggest_source_focus(source_id: str, start_ms: StrictInt, end_ms: StrictInt, analysis_id: str | None = None) -> dict:
    """Read-only static framing candidate from local M7 face framing evidence, or explicit center fallback. Apply returned focus to a segment with video.fit=cover; manual override allowed. No tracking or identification."""
    from .core.visual import suggest_focus
    return await sync_to_async(suggest_focus)(source_id,start_ms,end_ms,analysis_id)


@mcp.tool()
async def list_edit_versions(composition_id: str) -> dict:
    """Read versions and their private review_url. Use composition.latest_version.id as base_edit_id for revisions."""
    history = await sync_to_async(media.composition_versions)(composition_id)
    _edit_link(history["composition"]["latest_version"])
    for edit in history["versions"]:
        _edit_link(edit)
    return history


@mcp.tool()
async def render_composition(edit_id: str) -> dict:
    """Queue a low-resolution rendition of the specified edit version. Poll list_jobs for completion."""
    return _job_link(await sync_to_async(media.queue_rendition)(edit_id))


@mcp.tool()
async def inspect_source_audio(analysis_id: str, offset: StrictInt = 0, limit: StrictInt = 100) -> dict:
    """Read local M8 mono RMS/peak/noise estimates and paginated transcript-derived speech intervals. If reanalysis_required, queue retry_source_analysis."""
    from .core import audio_processing
    return await sync_to_async(audio_processing.inspect)(analysis_id, offset, limit)


@mcp.tool()
async def suggest_audio_treatment(project_id: str, segments: list[Segment]) -> dict:
    """Read-only conservative treatment and ducking proposal from completed local evidence; merge returned audio settings with music cues, then create/revise one edit."""
    from .core import audio_processing
    return await sync_to_async(audio_processing.suggest)(project_id, segments)


@mcp.tool()
async def inspect_audio_mix(edit_id: str) -> dict:
    """Read the frozen M8 audio settings, exact evidence IDs and applied gains for an immutable edit; list_edit_renditions exposes timing mapped for each FPS."""
    from .core import audio_processing
    return await sync_to_async(audio_processing.inspect_mix)(edit_id)


@mcp.tool()
async def inspect_source_analysis(source_id: str) -> dict:
    """Inspect a source and its recent analysis versions, job states, frame indices and timestamps."""
    return await sync_to_async(analysis.inspect)(source_id)


@mcp.tool()
async def read_source_analysis(analysis_id: str, offset: StrictInt = 0, limit: StrictInt = 100) -> dict:
    """Read completed source metadata, paginated silence intervals and scene changes, and timestamped frame index."""
    return await sync_to_async(analysis.read_analysis)(analysis_id, offset, limit)


@mcp.tool()
async def read_source_transcript(analysis_id: str, offset: StrictInt = 0, limit: StrictInt = 50) -> dict:
    """Page through locally generated speech transcript segments in original-source milliseconds. New analyses include words with estimated start_ms/end_ms and recognition probability. If word timing is unavailable, explicitly reanalyze the source; do not fabricate word boundaries."""
    return await sync_to_async(analysis.transcript_page)(analysis_id, offset, limit)


@mcp.tool()
async def inspect_speech_delivery(analysis_id: str, start_ms: StrictInt = 0, end_ms: StrictInt | None = None,
                                  take_gap_ms: StrictInt = 800) -> dict:
    """Read-only candidate takes, aligned gaps, possible language-specific filler words and exact repeated phrases from a completed local transcript. Windows up to 120 seconds, original-source timestamps; legacy transcripts have coarse segment timing. No new job, automatic edit, emotion inference or quality ranking. GPT selects takes using this evidence and the user's request."""
    return await sync_to_async(delivery.inspect)(analysis_id, start_ms, end_ms, take_gap_ms)


@mcp.tool()
async def get_source_frame(analysis_id: str, frame_index: StrictInt) -> Image:
    """Return one representative PNG frame from a completed analysis. Inspect its frame index for original-source timestamp."""
    path = await sync_to_async(analysis.frame_path)(analysis_id, frame_index)
    return Image(path=path, format="png")


@mcp.tool()
async def retry_source_analysis(source_id: str, language: StrictStr | None = None) -> dict:
    """Queue a new immutable analysis version. Optional language auto, pt (pt-BR) or en sets a persistent per-video override; project removes the override and follows the project default. Omitted keeps an explicit override, otherwise follows the current project default. An active job must finish or be cancelled before changing language."""
    return await sync_to_async(analysis.queue_analysis)(source_id, language=language)



@mcp.tool()
async def list_source_events(analysis_id: str, types: list[StrictStr] | None = None,
        start_ms: StrictInt | None = None, end_ms: StrictInt | None = None,
        min_score: StrictFloat = 0.0, order: str = "score", offset: StrictInt = 0, limit: StrictInt = 50) -> dict:
    """Read offline timestamped evidence (subject_motion, camera_motion, facial_change, pose_change, blur, framing, audio_peak). Scores indicate signal strength, not probabilities. Filter by overlapping source interval and use frame_indices with get_source_frame."""
    return await sync_to_async(intelligence.page)(analysis_id, types, start_ms, end_ms, min_score, order, offset, limit)


@mcp.tool()
async def list_project_highlights(project_id: str, source_ids: list[StrictStr] | None = None, limit: StrictInt = 50) -> dict:
    """Rank locally detected candidate moments across a project's sources. Returns coverage and exact analysis IDs; reanalyze older sources explicitly."""
    return await sync_to_async(intelligence.project_highlights)(project_id, source_ids, limit)


@mcp.tool()
async def queue_music_analysis(music_id: str) -> dict:
    """Queue local onset/beat analysis of an existing authorized library asset; never fetch remote audio. Returns a job receipt."""
    return await sync_to_async(music_analysis.queue)(music_id)


@mcp.tool()
async def inspect_music_analysis(music_id: str) -> dict:
    """Inspect versioned beat estimates and their processing status for an authorized music asset."""
    return await sync_to_async(music_analysis.inspect)(music_id)


@mcp.tool()
async def read_music_beats(analysis_id: str, offset: StrictInt = 0, limit: StrictInt = 100) -> dict:
    """Read paginated estimated beats and onsets in original-audio milliseconds; tempo may be uncertain; coverage can be partial."""
    return await sync_to_async(music_analysis.read)(analysis_id, offset, limit)


@mcp.tool()
async def suggest_highlight_montage(project_id: str, source_ids: list[StrictStr] | None = None,
        target_ms: StrictInt = 10000, clip_ms: StrictInt = 1000, music_id: str | None = None) -> dict:
    """Propose a read-only sequence of varied evidence-based clips, optionally aligning cut ends to reliable local music beat estimates. Returns existing composition segment schema, evidence and coverage; never creates an edit automatically."""
    return await sync_to_async(intelligence.suggest)(project_id, source_ids, target_ms, clip_ms, music_id)


def base(request):
    # There is deliberately no public arbitrary host support. For local CI
    # only, a trusted process environment may specify a fixed origin.
    configured=os.environ.get("FITA_MCP_BASE")
    if configured:
        return configured.rstrip("/")
    host=request.headers.get("host","")
    if (not HOST.fullmatch(host) or request.headers.get("x-forwarded-host") != host
        or request.headers.get("x-forwarded-proto") != "https"
        or request.headers.get("x-forwarded-prefix") != PREFIX):
        return None
    return "https://"+host+PREFIX

def metadata_url(resource, kind):
    from urllib.parse import urlsplit
    url=urlsplit(resource)
    return f"{url.scheme}://{url.netloc}/.well-known/{kind}{url.path}"

def no_cache(response):
    response.headers["Cache-Control"]="no-store"
    response.headers["Referrer-Policy"]="no-referrer"
    response.headers["X-Content-Type-Options"]="nosniff"
    response.headers["X-Frame-Options"]="DENY"
    return response

def bad(code="invalid_request", status=400):
    return no_cache(JSONResponse({"error":code},status_code=status))

async def health(request):
    return JSONResponse({"status":"ok","service":"mcp"})

async def protected_metadata(request):
    resource=base(request)
    if not resource:
        return bad()
    return no_cache(JSONResponse({"resource":resource,"authorization_servers":[resource],
        "scopes_supported":[security.SCOPE],"bearer_methods_supported":["header"]}))

async def authorization_metadata(request):
    resource=base(request)
    if not resource:
        return bad()
    return no_cache(JSONResponse({
        "issuer":resource,
        "authorization_endpoint":resource+"/oauth/authorize",
        "token_endpoint":resource+"/oauth/token",
        "response_types_supported":["code"],
        "grant_types_supported":["authorization_code","refresh_token"],
        "token_endpoint_auth_methods_supported":["none"],
        "code_challenge_methods_supported":["S256"],
        "client_id_metadata_document_supported":True,
        "scopes_supported":[security.SCOPE],
        "authorization_response_iss_parameter_supported":True,
    }))

def consent(resource, identifier, error=""):
    destination=escape(resource+"/oauth/approve",quote=True)
    text=f'''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
    <title>Fita · Authorize ChatGPT</title><style>body{{font:16px system-ui;max-width:420px;margin:8vh auto;padding:24px;color:#14201d;background:#f5f4ee}}input,button{{font:inherit;padding:12px;width:100%;box-sizing:border-box;margin:6px 0}}button{{background:#173c35;color:white;border:0;border-radius:8px}}p{{line-height:1.5}}</style>
    <h1>Connect Fita to ChatGPT</h1><p>Grant access to Fita's MCP read and write tools. Authenticate with your Fita account.</p>
    <p role="alert">{escape(error)}</p><form method="post" action="{destination}">
    <input type="hidden" name="request_id" value="{escape(identifier,quote=True)}">
    <label for="username">Username</label><input id="username" name="username" autocomplete="username" required maxlength="150">
    <label for="password">Password</label><input id="password" type="password" name="password" autocomplete="current-password" required maxlength="256">
    <button type="submit">Authorize ChatGPT</button></form></html>'''
    response=no_cache(HTMLResponse(text,status_code=403 if error else 200))
    response.headers["Content-Security-Policy"]="default-src 'none'; style-src 'unsafe-inline'; form-action 'self' https://chatgpt.com; frame-ancestors 'none'; base-uri 'none'"
    return response

async def authorize(request):
    resource=base(request)
    q=request.query_params
    if (not resource or q.get("client_id")!=CLIENT or q.get("redirect_uri")!=REDIRECT
        or q.get("response_type")!="code" or q.get("resource",resource)!=resource
        or q.get("code_challenge_method")!="S256" or not security.PKCE.fullmatch(q.get("code_challenge",""))
        or q.get("scope",security.SCOPE) not in ("",security.SCOPE) or len(q.get("state",""))>1024):
        return bad()
    if not await sync_to_async(security.initialized)():
        return no_cache(HTMLResponse("<h1>Fita setup required</h1><p>Create the first account in the private Fita web interface before connecting ChatGPT.</p>",status_code=409))
    pending=await sync_to_async(security.begin)(q["code_challenge"],resource,q.get("state",""))
    if not pending:
        return bad("temporarily_unavailable",503)
    identifier,browser=pending
    response=consent(resource,identifier)
    response.set_cookie("fita_oauth",browser,max_age=600,secure=resource.startswith("https:"),httponly=True,samesite="lax",path="/")
    return response

async def small_form(request):
    if not request.headers.get("content-type","").startswith("application/x-www-form-urlencoded"):
        return None
    from urllib.parse import parse_qs
    body=bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body)>16384:
            return None
    try:
        decoded=parse_qs(body.decode(),keep_blank_values=True,max_num_fields=16)
        if any(len(values)!=1 for values in decoded.values()):
            return None
        return {key:values[0] for key,values in decoded.items()}
    except (ValueError,UnicodeError):
        return None

async def approve(request):
    resource=base(request)
    if not resource:
        return bad()
    form=await small_form(request)
    if not form:
        return bad()
    identifier=form.get("request_id","")
    browser=request.cookies.get("fita_oauth","")
    # Form token is bound to an HttpOnly same-site browser cookie.
    from django.utils import timezone
    from fita.core.models import Authorization
    pending=await sync_to_async(lambda:Authorization.objects.filter(pk=identifier,resource=resource,
          browser_hash=security.digest(browser),expires_at__gt=timezone.now()).exists())()
    if not pending:
        return bad("invalid_request")
    user = await sync_to_async(security.authenticate_user)(form.get("username"),form.get("password"))
    if user is None:
        return consent(resource,identifier,"Invalid credentials or temporarily locked. Try again.")
    result=await sync_to_async(security.approve)(identifier,browser,resource,user)
    if not result:
        return bad()
    code,state=result
    response=no_cache(RedirectResponse(REDIRECT+"?"+urlencode({"code":code,"state":state,"iss":resource}),status_code=303))
    response.delete_cookie("fita_oauth",path="/")
    return response

async def token(request):
    resource=base(request)
    form=await small_form(request)
    if not resource or not form or form.get("client_id")!=CLIENT or form.get("resource",resource)!=resource:
        return bad("invalid_client")
    if form.get("grant_type")=="authorization_code" and form.get("redirect_uri")==REDIRECT:
        result=await sync_to_async(security.exchange)(form.get("code"),form.get("code_verifier"),resource)
    elif form.get("grant_type")=="refresh_token":
        result=await sync_to_async(security.rotate)(form.get("refresh_token"),resource)
    else:
        return bad("unsupported_grant_type")
    return no_cache(JSONResponse(result)) if result else bad("invalid_grant")

class ProtectedMCP:
    def __init__(self, downstream):
        self.downstream=downstream
    async def __call__(self, scope, receive, send):
        request=Request(scope,receive)
        resource=base(request)
        if not resource:
            return await bad()(scope,receive,send)
        from urllib.parse import urlsplit
        u=urlsplit(resource)
        if request.headers.get("origin") not in (None,"https://chatgpt.com",f"{u.scheme}://{u.netloc}"):
            return await Response(status_code=403)(scope,receive,send)
        header=request.headers.get("authorization","")
        bearer=header[7:] if header.startswith("Bearer ") else ""
        if not await sync_to_async(security.valid)(bearer,resource):
            challenge='Bearer resource_metadata="'+metadata_url(resource,"oauth-protected-resource")+'"'
            return await Response(status_code=401,headers={"WWW-Authenticate":challenge,"Cache-Control":"no-store"})(scope,receive,send)
        # Use only the authenticated DevStack resource, never arbitrary request URLs,
        # credentials, query strings or bearer tokens.
        origin = ""
        if u.scheme == "https" and HOST.fullmatch(u.netloc) and u.path == PREFIX:
            origin = f"https://{u.netloc}:10000"
        context = _review_origin.set(origin)
        try:
            return await self.downstream(scope,receive,send)
        finally:
            _review_origin.reset(context)

transport=mcp.streamable_http_app()
@asynccontextmanager
async def lifespan(_app):
    async with mcp.session_manager.run():
        yield

app=Starlette(routes=[
    Route("/healthz",health,methods=["GET"]),
    Route("/.well-known/oauth-protected-resource",protected_metadata),
    Route("/.well-known/oauth-authorization-server",authorization_metadata),
    Route("/oauth/authorize",authorize,methods=["GET"]),
    Route("/oauth/approve",approve,methods=["POST"]),
    Route("/oauth/token",token,methods=["POST"]),
    Mount("/",app=ProtectedMCP(transport)),
],lifespan=lifespan)
