# Fita

Self-hosted, AI-assisted video editing. Django / React / SQLite / Huey / FFmpeg.
See [ROADMAP.md](ROADMAP.md) for the approved milestones.

## M10 — Review a project

**Projects** opens the last project used on this device. Switch projects using the selector.
Use **Manage** to create or organize a collection or project, or reuse a video.
**Originals** holds uploads, analysis progress and source previews. **Compositions**
lists the most recently revised cuts first. Open one to watch, download or render a
particular version. The player stays on the selected file if a new render arrives.

**Library** holds reusable music. **Activity** shows progress, retry, cancellation
and cleanup, with links back to the original, music or exact composition version.
**Settings** groups processing profiles, storage and diagnostics.

### Request another pass

Give ChatGPT the change in natural language. For an existing cut, use MCP
`list_edit_versions`, then `revise_composition` on the same composition ID with
the complete ordered segments and the latest edit ID as `base_edit_id`.
If a newer version already exists, re-read the history and reconcile the request.
Older clients can omit this guard. Omitted audio and video inherit the latest
settings. Start a separate composition only for a distinct edit.

Use `render_composition` or `export_composition` for the chosen immutable edit ID.
Check the job status before reporting completion. The private `review_url`
opens that version after sign-in, including when the render is still pending.
It requires private network access to the web service. It grants no permissions.

**Edit decisions** shows stored data. Choose a numbered clip or an audio cue to
seek. The player uses the file's captured frame boundaries when available and
falls back to recipe times for older files. Speed ramp pieces appear as one clip.
To change a cut or its mix, return to ChatGPT. Viewing, seeking and downloading
leave the original media and version history intact.

## M0 — Connectivity & Foundation

This initial vertical slice contains a private shared workspace with Django accounts, a separate
authenticated MCP server and a Huey worker. The smoke job creates a one-second
silent synthetic video and PNG (no personal media or audio). M1 extends this foundation
with real imports and multi-source compositions. No paid AI API is used.

### Run locally

```sh
docker compose -f .devstack/compose.yaml up --build -d
docker compose -f .devstack/compose.yaml exec web python manage.py smoke_worker
```

The deployment Compose file intentionally exposes **no host ports**. Use the
DevStack configuration below (or an independently configured trusted local
HTTPS reverse proxy). Named volume `fita-data` contains SQLite, Huey's queue,
the Django secret and outputs. Do not use `down -v` on a real installation.

### DevStack 0.7.19+

Import the GitHub repository as project slug **fita** using its desired branch.
The `.devstack/` manifest declares `web` (private) and `mcp` (public opt-in);
it also registers the `smoke-worker` task. Activate the project. Enable private
application HTTPS Serve :10000 and public application HTTPS Funnel :443 in
DevStack only when needed. The project route URLs will be:

- Private web: `https://<node>.<tailnet>.ts.net:10000/fita/web/`
- Public MCP: `https://<node>.<tailnet>.ts.net/fita/mcp`

Both routes have no directly published container port. The public interface
is MCP only; the web and its setup route are private. The first visit via the
private route lets you create the first Django administrator (username and
password, with Django password validators). There is no default password or
public registration/setup API. Keep the private Tailscale ACL restricted to
trusted devices. Additional accounts can be created using Django management
commands, for example `docker compose -f .devstack/compose.yaml exec web python manage.py createsuperuser`.
All active accounts currently share the same workspace and tool permissions;
per-user project access and an account management UI are not part of M0.

To connect ChatGPT on the web: create a custom MCP plugin, use the public MCP
URL without a trailing slash, choose OAuth, and authorize using the private
workspace's username and password. The OAuth browser goes to a dedicated Fita
authorization form, not DevStack's dashboard. The server supports the known
ChatGPT CIMD client and authorization-code S256 PKCE, bearer access tokens,
refresh rotation and scoped metadata. Tokens are bound to the authorizing Django user and are rejected while the account is disabled or after its password changes. Other OAuth clients are not supported
in M0. The plugin must be tested with the actual ChatGPT client.

Upgrading the provisional M0 database preserves jobs and migrates an existing
owner password to the Django username `owner`; previously issued MCP tokens
and sessions require a fresh login/authorization.

Try: "Check Fita status", "Queue a synthetic smoke job", "List jobs", and
"Retrieve the first frame from the completed job". The job receipt is not a
completion receipt. Use the web studio to inspect the rendered preview.

For development updates, keep the desired review branch checked out, enable
repository auto-update (fast-forward only), and set repository reactions to
redeploy web, mcp and worker. Managed manifest changes require the DevStack
source review/apply workflow; switching branches does not automatically
replace managed snapshots. After merging the PR, switch to main deliberately.

### Rendering settings

The Compose environment defines low-resource `FITA_PREVIEW_WIDTH`,
`FITA_PREVIEW_HEIGHT`, `FITA_PREVIEW_FPS` and corresponding `FITA_EXPORT_*`
variables. Synthetic demo preview uses its profile; full composition rendering
and editing settings are future milestones.

### M1 — First Composition

From the private web workspace, create a collection and a project, then upload two
MP4/MOV or Matroska/WebM videos. Original files are written once to UUID-based
paths in the private data volume and SHA-256 hashed. The web download and playback
endpoints require Django authentication and support a single HTTP byte range.
Uploads are bounded to 1 GiB per file by default (and maximum); source duration
is bounded to 60 minutes. Both remain configurable downward with
`FITA_MAX_UPLOAD_BYTES` and `FITA_MAX_SOURCE_MS`. These are media limits and also
apply to audio-only library uploads; composition duration remains limited to
120 seconds. Only the private web route accepts media file uploads. Its request
body limit is 1 GiB + 1 MiB for multipart overhead and its request timeout is
60 minutes; the public MCP route remains unchanged.

For existing DevStack installations, apply the updated private web route via
Source review/apply (or update the existing managed web route to body limit
`1074790400` bytes and timeout `3600` seconds). A Git update/redeploy by itself
does not change the managed route. Remove any lower environment overrides or
update them if appropriate. Ensure sufficient free disk space for the original,
temporary upload copies and analysis artifacts. Uploads remain single multipart
requests; retries after interruption still restart the transfer.

Use the Fita MCP to inspect the project, create a composition, and render its
preview. For example, with the actual project and source IDs from the application:

```json
{"project_id":"<project UUID>","name":"First cut","segments":[
  {"source_id":"<first UUID>","start_ms":0,"end_ms":1500},
  {"source_id":"<second UUID>","start_ms":200,"end_ms":1600}
]}
```

Call `create_composition`, then `render_composition` with its returned edit ID;
poll `list_jobs` and play the completed preview from the private workspace.
`revise_composition` creates a new immutable edit version and preserves earlier
versions. Each interval is half-open, with integer millisecond timestamps in the
original source. Output boundaries are exact frame indices at the stored preview
FPS; each interval rounds up to a whole output frame, reported in the rendition
profile. Audio is preserved when present, with silent intervals for silent sources.
If every source is silent the rendered video has no audio track. The first version
limits recipes to 16 segments and 120 seconds of requested duration.

For an opt-in synthetic end-to-end worker smoke: 

```sh
docker compose -f .devstack/compose.yaml exec web python manage.py smoke_composition
```

This creates synthetic records, never reads personal media, and verifies original
hashes and the rendered preview.

### Limitations

M3 supports source analysis, bounded editorial recipes, captions and final export. M4 adds a local audio library and optional background mixing; M5 adds workspace media management and job recovery. A single worker processes bounded
jobs and reconciles interrupted work; the private web authentication and MCP access are separate
from the DevStack operator session. Runtime switching makes Fita temporarily
unavailable without deleting its named volume. For security, never publish
the private web setup route or include private media in CI.

### M2 — Media Intelligence

Every successful source upload now creates a durable, versioned analysis job.
The worker also queues existing M1 sources without analysis automatically
during reconciliation. Originals and previous compositions are unchanged.

Each analysis generates a lightweight aspect-preserving preview, detects
silences (FFmpeg, -35 dB / 300 ms) and visual scene changes (on the preview),
and extracts up to 16 representative PNG frames. Frame timestamps are mapped
to the original timeline at the preview frame rate. Source metadata and the
analysis profile are recorded per version.

Speech transcription uses **faster-whisper** locally on CPU with INT8 and the
multilingual `tiny` model by default. The first speech-containing source may
take longer while the model weights download from Hugging Face to the
persistent `/data/models` cache. No source media or audio is sent to a model
API. A missing model/network failure is surfaced as a failed job; retry
after access is restored. Sources without audio or with entirely silent
audio have an explicit transcription status instead of invented text.
`FITA_WHISPER_MODEL` (tiny/base/small/medium), `FITA_WHISPER_THREADS` (default
2), and `FITA_TRANSCRIPTION_TIMEOUT` (default 3600 seconds) are optional
configuration variables. Changing the settings does not alter older analysis
versions; use the retry tool to create a new version.

The web workspace displays each source's analysis status and its preview.
Through MCP, call `inspect_source_analysis` with a source ID,
`read_source_analysis` for scenes/silences/frames, `read_source_transcript`
for paginated speech segments, and `get_source_frame` for an indexed PNG.
`retry_source_analysis` creates a new version, preserving existing results.
Poll `list_jobs` for completion. All media artifacts remain on the workstation;
authenticated MCP access returns only requested analysis or frames.


### M3 — Editorial Workflow

Use `suggest_editorial_edit(project_id, source_ids)` for a read-only proposal
based on the latest completed analysis of each ordered source. Optional
`remove_silence`, `include_captions`, `min_silence_ms` (500) and
`keep_silence_ms` (150) control the proposal. Check the cuts against the
transcript and scene/frame analysis; the proposal is not an automatic edit.
Silence cuts keep a margin around speech; intervals shorter than a preview
frame are not included. Captions that intersect a cut are clipped to the
retained interval. A long or highly fragmented proposal may exceed existing
composition bounds; select a shorter recipe rather than silently truncating.

Pass the proposed segments to `create_composition` or `revise_composition`.
The original required fields (`source_id`, `start_ms`, `end_ms`) are unchanged.
Optional fields are:

- `analysis_id`: completed analysis belonging to that source.
- `fade_in_ms` and `fade_out_ms`: non-overlapping fades from/to black,
  with corresponding audio fades when audio exists (not cross-dissolves).
- `zoom_start`, `zoom_end`: centered linear zoom, 1–2; default 1, or hold
  the starting zoom if the end is omitted.
- `captions`: ordered non-overlapping plain-text objects with
  `start_ms`, `end_ms` in **original source time**, and `text`.

Example segment (replace the source ID):
```json
{"source_id":"SOURCE_UUID","start_ms":1000,"end_ms":4000,
 "fade_in_ms":250,"fade_out_ms":250,"zoom_start":1,"zoom_end":1.2,
 "captions":[{"start_ms":1200,"end_ms":3000,"text":"Example caption"}]}
```

Queue `render_composition(edit_id)` for preview, or explicitly call
`export_composition(edit_id)` for a final MP4 using the configured export
profile (default 360 × 640, 12 fps vs. 180 × 320, 8 fps preview). The private
web UI provides the latest version's previews and an export/download action.
`list_edit_renditions(edit_id)` returns job states and captured output
profiles (including exact frame boundaries for cuts and captions). Each
new profile maps cumulative cut timestamps to the nearest output frame, with at least
one frame per segment, so independent rounding cannot accumulate drift against
the continuous audio clock. Existing rendition profiles remain immutable.
Captions, fades and video boundaries are quantized; music cues are clipped to
the actual output duration. At very low output FPS, the one-frame minimum
can require more timing deviation or a longer rendition. The worker checks the encoded frame count.
Captions are burned in with a fixed style; their wording and timing can
be corrected through a new version. Existing versions and original files
are unchanged. No new audio is generated or added. Final exports preserve
source audio when present; silent segments remain silent.


### M4 — Audio & Music

The private web workspace has a shared **Music library**. Upload an audio-only
file (MP3, WAV, M4A/AAC, FLAC, Ogg/Opus or supported Matroska/WebM audio) and
explicitly confirm permission to use it. The original is stored immutably in
`/data/music/<uuid>/original` with its hash and probed duration. It can be
downloaded from the authenticated web UI. Existing media and edit versions are
preserved by an additive database migration. No remote music downloads,
music generation, automatic track selection or external model calls are used.

Call `list_music_library()` or `inspect_music_asset(music_id)` via MCP to
choose an uploaded asset. Pass an optional `audio` recipe to
`create_composition` or `revise_composition`, alongside the M3 video segments:

```json
{"source_gain_db":0,
 "background":{"music_id":"UPLOADED_AUDIO_UUID","start_ms":2000,"end_ms":8000,
    "output_start_ms":0,"gain_db":-18,"fade_in_ms":300,"fade_out_ms":500,
    "loop":true}}
```

- The source audio retains the M3 cuts, synchronization and segment fades.
  `source_gain_db` and background `gain_db` independently accept -60 to +12 dB.
  Defaults: source 0 dB, background -18 dB.
- `start_ms` and `end_ms` refer to the original audio file (default full asset).
  `output_start_ms` is the placement in edited-output time (default 0).
  Optional `output_end_ms` stops the music at that edited-output timestamp.
  Without it, the track is bounded by the actual frame-rounded rendition end.
- Without looping, a short clip plays once and the remaining background is
  silent. With looping, repeat only the selected interval until the requested
  output end. Loops must be at least 100 ms. Fade in/out apply to the complete
  audible placement, not to each repetition.
- Each rendition stores the exact 48 kHz output-sample plan. The mixer preserves
  source audio, adds the authorized track at the specified gain, limits peak
  levels before AAC encoding, trims/pads to the video frame clock and validates
  output duration. It does not automatically duck speech or crossfade loop seams.
  Choose an appropriate track and gain for intelligibility.
- An omitted audio recipe on revision preserves the previous settings; an
  explicit empty object `{}` resets to source-only audio. A supplied recipe
  replaces the previous one. Invalid timestamps, fades, gain or missing
  assets are rejected before rendering.

Review the preview in the project, revise the composition if necessary, then
explicitly export the chosen version. CI uses silent audio and diagnostic test-tone fixtures (no
generated or protected music); use your own uploaded authorized audio for real
listening acceptance.

### M5 — Media Management

The private web workspace supports renaming collections, renaming/moving projects
and reusing a video from another project without uploading or duplicating its
original bytes. A reused video receives a project-local ID and independent
analysis; the original hash and download remain identical. Existing edits and
music-library references are unchanged.

Processing profiles are workspace-wide, persisted in SQLite, and editable in the
web UI or through `get_processing_profiles`, `update_processing_profiles` and
`reset_processing_profiles`. Choose even dimensions and integer frame rates:
analysis up to HD (1–15 fps), preview and export up to Full HD (1–30 fps), portrait
or landscape. Existing deployment defaults remain low-resource. New jobs capture
their settings; modifying a profile never changes previous analysis, recipes or
renditions. Analysis may orient its canvas to match the source. Preview and
export use the configured canvas. Use a lower profile on modest hardware.

Job history prioritizes active jobs and supports pagination, stage/progress,
cancellation, retry with the original profile, and bounded stale-heartbeat
recovery. FFmpeg progress is based on output time within a processing stage.
Whisper reports its stage rather than estimating transcription completion.
Cancellation terminates the active subprocess when possible. Three interrupted
attempts require explicit retry. The worker is intentionally single-process
(single consumer thread); do not scale worker replicas.

Storage shows unique original video bytes, reused references, authorized audio,
generated artifacts, local models and available disk space. Clear generated files
of completed renders or unsuccessful jobs only after explicit confirmation.
Completed source analysis is retained to preserve frame and transcript references.
Originals, music assets, edit versions and job history are never deleted by this
operation. Re-render an existing version to regenerate a cleared export or preview.

The shared music library remains workspace-wide; the supplied catalog is introduced in M6. No visual timeline or external media acquisition is added.

### M6 — Music Catalog

The Music library brings bundled and uploaded tracks together in one discovery
view. Eleven original instrumental beds generated with OpenAI Sound are bundled as compact
MP3 files, with no paid API or external network access required at runtime.
The catalog manifest records the hash and provenance of each version. The
audio is trimmed and faded at its ending; it is not guaranteed to be a
seamless loop. BPM is optional and omitted where not verified. Browse with mood,
genre and energy filters; preview one track at a time. Favorites are saved in
the current browser. Upload and provenance controls remain available without
cluttering discovery. Imported catalog tracks are shown once, with their reusable ID.

Preview a track, review its usage and attribution information, then explicitly
confirm permission to import it. Imported versions are stored as immutable
audio originals in the existing shared library; importing the same catalog
version again returns the same music ID without duplication. Nothing is
automatically assigned to a project. Existing music assets remain available;
their earlier owner authorization is retained even when detailed provenance was
not supplied. Optional provenance, permission/license, permitted uses, source
reference, mood, genre, energy (1–5), tags and BPM can be supplied on new uploads. Source references
are metadata only; Fita never downloads them.

Use `list_music_catalog(query="", mood="")` to discover bundled tracks and
whether an asset already exists. After explicit owner approval, call
`import_catalog_track(catalog_id, authorized=true)` to obtain the library
music ID. Use `list_music_library(query="", mood="")` and
`inspect_music_asset(music_id)` to find reusable audio and provenance.
Use the resulting music ID with the existing immutable audio recipe.

The catalog records that the audio was generated for Fita; users must review
their intended use under applicable terms and rights. There is no guarantee
of clearance for every specific use or of seamless looping. The MIT software
license is not a representation about third-party rights in audio.


### M6 — speech-aware mixing

A segment may specify `source_gain_db` (-60 to +12 dB) to override the composition's
default original-audio gain. Omitted values inherit the default. The single
background track may specify `gain_keyframes`, up to 32 points with strictly
increasing integer `time_ms` and `gain_db` (-60 to +12). Time is relative to
the beginning of the background playback, **not** the original track or video;
the first point must be at 0, and points must be within the playable interval.
Gain is smoothly interpolated in dB, holds after the final point, and overrides
fixed `gain_db`. Track fades, placement and looping still apply independently.
For example, music under speech can start at -24 dB, ramp to -4 dB for a montage,
and return to -24 dB before the ending speech. A single music input continues
across source cuts. Both the edit recipe and rendition plan retain the settings.
Existing recipes remain compatible. No automatic movement detection is required.

### M6 — multiple music cues

For distinct music in different sections, use `audio.backgrounds` instead of
`audio.background`. Supply 1–8 independently authorized music assets or repeated
references, in playback order. Every cue requires explicit `output_start_ms`
and `output_end_ms` on the edited timeline. Cues do not overlap; gaps are
music-free. Each cue supports its own original source interval, gain, keyframes,
fades and looping. Omitting all cues keeps only original source audio. Old
single-background recipes remain valid. Both preview and export use the same
48 kHz cue placement and preserve the full video duration. Speech-original
gain can be independently specified for each video segment.

### M7 — local audiovisual evidence

New source analyses capture a distinct detector profile (default 640 px maximum
side, 12 FPS motion/quality, 6 FPS face/pose). OpenCV estimates global camera
motion and residual frame activity; MediaPipe estimates facial blendshape
changes, visible body-joint movement and face framing. Local RMS windows
identify acoustic peaks. Blur uses a heuristic sharpness measure. These
are signal estimates, **not** emotion recognition, identification, laughter
classification, or guarantees that a moment is interesting. Sampling may miss
very brief events, obscured faces or poses; detector diagnostics distinguish
unavailable models, failures and successful runs with zero detections.

The Docker build provisions official fixed-version [Face Landmarker](https://ai.google.dev/edge/mediapipe/solutions/vision/face_landmarker)
and [Pose Landmarker Lite](https://ai.google.dev/edge/mediapipe/solutions/vision/pose_landmarker)
assets, verifying SHA-256. In a non-Docker environment, explicitly run
`python -m fita.core.model_assets /path/to/models` from backend and set
`FITA_VISION_MODELS_DIR`. No vision-model or music downloads occur during
inference. FFmpeg/Whisper continue to handle the existing analysis stages.
Detector failures do not invalidate the existing scene/transcript results.
The captured profile and model checksums are immutable; same-byte source reuses
can reuse successful detector evidence with the same profile and regenerate
local frame references. Existing successful M6 results stay untouched until
the owner requests a new analysis.

New MCP workflow:
1. `retry_source_analysis` for old sources; wait for a completed job.
2. `list_source_events` filters events by type, interval, score and pagination.
   Use `get_source_frame` with returned analysis ID and frame indices (nearest
   available preview timestamps). At most 24 additional highlight frames are
   generated beyond the normal frame budget.
3. `list_project_highlights` ranks candidates across up to 100 sources;
   the coverage report identifies missing analyses and detector statuses.
4. New authorized music imports queue local beat analysis when capacity permits;
   use `queue_music_analysis` on existing music or when automatic queueing was
   skipped. `inspect_music_analysis` and `read_music_beats` expose versioned
   tempo estimates, beats and onsets. Analysis is capped at the first five
   minutes and explicitly reports partial coverage; tempo may be uncertain.
5. `suggest_highlight_montage` returns a read-only candidate recipe and
   supporting evidence, alternating sources where possible and avoiding
   overlapping clips from the same source. Optional music beat analysis can
   guide nearby cut boundaries; this does not attach music or create a new
   composition. Review before passing the segments to existing edit tools.

Profile overrides through MCP affect new jobs only. Detector FPS is bounded to
4–24, landmark FPS to 1–detector FPS, maximum side to 160–960 even pixels.
Actual processing cost depends on the CPU and source length; jobs remain
cancellable, with timeouts and temporary detector media removed after execution.


### M8 — local audio processing

New source analyses (pipeline 5) include versioned mono PCM RMS/peak dBFS, speech RMS, a conservative stationary noise-floor estimate from non-speech windows, and local transcript/VAD-derived speech intervals. These are estimates, not integrated LUFS, true peak, speaker identification or a guarantee that a non-speech sound is unwanted. Existing sources can be explicitly reanalyzed with the existing analysis tool.

- `inspect_source_audio(analysis_id, offset, limit)` returns bounded measurements and speech intervals.
- `suggest_audio_treatment(project_id, segments)` returns read-only conservative audio settings; merge them with existing desired music cues before creating a composition.
- `inspect_audio_mix(edit_id)` reports frozen treatment/evidence. `list_edit_renditions` reports output-clock ducking per rendition.
- In a new composition or revision, use `audio.treatment` with `denoise` = auto/off/light/medium/strong; `normalize` and `compress` are booleans. An empty treatment object opts into auto denoise and bounded speech normalization; compression defaults off. Override individual fields with `segment.audio_treatment`. Without a treatment or ducking request, legacy behavior remains unchanged.
- `audio.ducking` supports enabled, depth_db (0–30 dB), attack_ms and release_ms (10–3000 ms). Attenuation applies only to existing music cues and multiplies their original gain/keyframes. It does not insert music into silent gaps. Muted source segments do not trigger ducking.
- Auto denoise uses conservative FFT reduction only when the source has estimated speech and a sufficiently stable background noise measurement. Auto normalization uses source speech RMS at a target of -20 dBFS with bounded gain (-12 to +6 dB) and measured peak headroom. Missing evidence is reported; no invented speech intervals or gain boosts. Manual denoise can operate without evidence. The FFT filter's 25 ms latency at 48 kHz is compensated before the segment joins.
- Treatment and local evidence are frozen when the new immutable edit is created. The renderer maps speech intervals onto the actual cumulative frame clock and keeps the existing 48 kHz sample clock and peak limiter. Preview/export use the same frozen treatment; prior originals, edits and rendered files stay unchanged. There is no intermediate approval or automatic second preview.

Stationary-noise reduction will not isolate overlapping speakers or remove arbitrary music, wind, reverberation or nonstationary background sounds. A human can revise an edit if the automatic result is unsatisfactory.

### M9 — advanced editorial tools

Retiming is opt-in on each immutable segment. Use `speed` (0.5–2.0, 1 is normal)
and/or `freeze_ms` (0–10000 ms) in `create_composition` or
`revise_composition`. For example:

```json
{"source_id":"SOURCE_UUID","start_ms":1000,"end_ms":3000,"speed":2.0,"freeze_ms":500}
```

The segment above plays 2000 ms of original footage in 1000 ms, then holds its
last rendered moving frame for 500 ms. The original audio is silent during
the hold; background music continues. FFmpeg atempo preserves pitch within
its supported range (speech quality can vary). Captions remain specified in
original-source time and are mapped to moving output time, without extending
into the hold. M8 source treatments still apply to original samples, and speech
intervals are mapped to the new output clock before calculating ducking.
Fade lengths continue to use edited-output milliseconds.

The stored edit duration is the sum of transformed segment durations minus
transition overlaps, rounded to integer milliseconds. Preview/export use cumulative
nearest-frame boundaries; the profile exposes `source_playback_frames` for
transformed segments before the tail hold, as well as `output_start_frame` and
`output_end_frame`. Music cues remain in edited-output time. Freeze does not
synthesize motion or speech. Legacy recipes and captured job profiles retain
their original timing semantics.

**Speed ramps.** Instead of `speed`, specify `speed_ramp: {"start":0.5,"end":2,"steps":4}`.
This approximates a ramp by 2–8 constant-rate pieces, each at least 250 source
milliseconds; it is not continuously interpolated. A ramp cannot include animated
zoom or fades, or be adjacent to a visual transition. The final freeze is optional.
Captions and local speech evidence are mapped through the same piecewise timeline.

**Framing and color.** Supply an optional composition-level `video` object:

```json
{
  "aspect_ratio": "9:16",
  "fit": "cover",
  "caption_style": {"position":"bottom","size_pct":7,"bold":true},
  "overlays": [{"start_ms":0,"end_ms":1200,"text":"Hello!","style":{"position":"top","animation":"fade"}}]
}
```

Supported formats are 9:16, 16:9, 1:1 and 4:5; fit is contain (letterbox) or
cover (crop). Segment-level `crop` specifies normalized x, y, width, height,
and `focus` specifies normalized x, y in the displayed source. Use
`suggest_source_focus` with an interval to obtain a read-only static focus suggestion
from completed M7 framing evidence. The tool explicitly reports a center fallback
when evidence is missing; it does not track a moving subject. A segment can
also specify `color` with brightness (-0.25–0.25), exposure (-1–1), contrast
(0.5–1.5), saturation (0–2), temperature (-1–1), sharpness (0–1.5) and
monochrome (boolean). Values are bounded editing controls, not calibrated color units.

**Captions.** Composition defaults can be overridden per source caption or
output overlay. Styles support position (top/center/bottom), size_pct (3–15),
color, outline_color, outline_width (0–5), bold, highlight_color and animation
(none/fade); colors use #RRGGBB. Use `emphasis: [0,2]` for static word highlighting,
or ordered `word_timings: [{"index":0,"start_ms":500,"end_ms":800}]` for
active-word highlighting. Word timings must be explicitly supplied within the
caption/overlay interval and take precedence over fade animation; no timing is
inferred. Source captions use original-source milliseconds; overlays use edited
output milliseconds. Text is plain text, not ASS markup.

**Transitions and independent dialogue.** On a segment other than the last,
specify `transition_out: {"type":"dissolve","duration_ms":500}` (also slide_left
or slide_right; 100–2000 ms). The next clip overlaps, shortening the final
composition. Linked audio crossfades; captions switch at the overlap midpoint.
Three-way overlaps and transitions adjacent to a speed ramp are rejected.
Per-segment `audio_fade_in_ms` and `audio_fade_out_ms` override linked audio fades
independently from visual fades.

Use `audio.dialogue` for speech or other original audio across visual inserts:

```json
{"dialogue":[{"source_id":"SOURCE_UUID","start_ms":1000,"end_ms":3000,"output_start_ms":0,"source_gain_db":0}]}
```

These independently placed original-audio cues replace all video-linked source
audio; gaps are silent and an explicit empty dialogue list mutes all original
audio. Up to 16 ordered, non-overlapping cues from the same project are supported.
Each may include an analysis_id, source gain, fade-in/out and audio_treatment.
Music remains separate; M8 speech-aware ducking uses the independent dialogue
when present. Use this to place narration across B-roll, including J/L cuts.

All new fields are validated and stored in immutable recipes; preview and export
share the same timing rules. Omit video/audio on revision to retain the prior
recipe; pass an empty object to reset. Existing records keep their original
timing and rendering defaults.

### Word-level speech cuts

New source analyses enable faster-whisper word timestamps locally. The existing
`read_source_transcript` tool returns optional `segments[].words` entries
containing text, original-source start/end milliseconds and recognition
probability. An older successful analysis remains immutable and may report
`word_timing: unavailable`. Reanalyze the desired source explicitly to obtain
word estimates. Alignment estimates are not guaranteed phoneme boundaries.

### Media cleanup through MCP

Use existing collection/project inspection and `list_cleanup_candidates(kind)`
(`sources`, `music`, `jobs`, or `pending`) to find candidates. These are
advisory results, not automatic deletion rules. Successful rendered previews
and exports may still be valuable. Completed source-analysis artifacts cannot
be purged individually.

1. Call `preview_media_cleanup(selection)` with explicit IDs, e.g.
   `{"project_ids": ["…"], "job_ids": ["…"]}`. Other selection keys are
   `collection_ids`, `source_ids`, `music_ids`, and `pending_ids`.
   The response lists affected entities (including every version of deleted
   projects), estimated on-disk bytes, and blockers.
2. Review the exact plan with the owner. An original reused in a retained
   project or a source/music track referenced by any retained edit version
   cannot be deleted. Remove only unused aliases or explicitly select all
   dependent projects if the owner really wants to delete them. Cancel/wait
   for active jobs before previewing again.
3. Only after explicit owner confirmation, call `apply_media_cleanup` with the
   identical selection, returned revision and `confirm: true`. A changed
   plan is rejected. Job-only cleanup preserves recipes and history; project
   and collection deletion permanently removes their contained metadata.
   No automatic age-based deletion or arbitrary path deletion is performed.
4. Check the receipt. A partial cleanup exposes failed job purges and pending
   filesystem cleanup IDs. Preview a new selection of those IDs before retrying.
   Pending directory removals survive process restarts, and can also be found
   using `list_cleanup_candidates("pending")`. A receipt's byte estimate is
   not a guarantee of disk space recovered.

Music and source imports still use the private web UI. A collection deletion
does not delete shared/global music, unless the owner explicitly selects that
music and no retained edit refers to it.

### Speech delivery review through MCP

Fita keeps local multilingual Whisper automatic language detection by default.
Each project has a `transcription_language` preference: `auto`, `pt`
(Brazilian Portuguese), or `en`. All existing projects initially default to
`auto`. Choose this when creating a project or in **Projects → Manage**;
MCP `create_project` and `update_project` accept the same field. New uploads,
linked originals and new analyses without a video override capture the
project's current setting.

If a particular recording needs a different language, request a new immutable
analysis with `retry_source_analysis(source_id, language="pt")`, `"en"`,
or `"auto"`. This sets a per-video override that persists on subsequent new
analyses when language is omitted. Use `language="project"` to remove the
override and resume inheritance. An active analysis cannot change language or
override mode in place; retrying the same failed job preserves its captured
profile. Changing a project setting never rewrites old results, queued
profiles or existing edits. Responses expose the requested language,
recognized language and whether the setting came from the project or video.
Legacy explicit pt/en profiles remain overrides; old auto profiles without
provenance follow the project on their next new analysis. This is language
selection, not translation or a guarantee of recognition accuracy for
accents or background noise.

For short talking-head videos with multiple attempts:

1. Inspect the completed analysis and read its transcript as needed.
2. Call `inspect_speech_delivery(analysis_id, start_ms=0)`. It reads existing
   transcript and acoustic evidence without decoding media, creating a job,
   downloading a model, or modifying anything. Select intervals up to 120
   seconds (use `window.next_start_ms` to inspect a longer recording).
3. Compare gap-based candidate takes, observed words per minute, possible
   English/Portuguese filler tokens, exact repeated 3–8-word phrases, and
   transcript gaps with measured acoustic-silence overlap. Tune
   `take_gap_ms` (400–3000 ms; default 800) if needed. Source-wide speech RMS
   and peak levels are included where available.
4. Use these hints plus the script, timestamped transcript and original
   media context to choose a coherent, natural edit. Preserve complete
   thoughts and avoid automatically deleting every reported filler or gap.

Word boundaries and recognition probabilities are Whisper estimates.
Older analyses without word alignment have segment-level evidence only; no
word boundary is fabricated. Exact repeated phrases may miss paraphrases or
stutters. Filler tokens may be ordinary words and pauses may be intentional.
This is **not** emotion, sentiment, speaker-confidence, or delivery-quality
classification. The GPT editor still selects the takes; there is no automatic
composition or A/B approval flow. Existing audio-quality measurements are
source-wide, not per-take vocal-energy metrics. Consider optional heavier
analysis only after measuring real workloads (issue #18).
