# Fita roadmap

Fita is a self-hosted, AI-assisted audiovisual editor. It is developed as a public MIT-licensed monorepo with Django/Python, React/TypeScript, SQLite, Huey and FFmpeg. One Docker Compose project runs independently deployable web, MCP and worker processes, with local persistent media and database volumes. Development and initial use target DevStack's Active Project Runtime; no managed-service migration or MVP-consolidation milestone is required.

Development proceeds through vertical slices. The first composition validates the full stack, including multiple source videos, before expanding processing and editorial capabilities. Originals remain immutable. The initial single-owner web authentication uses a master password; the MCP transport must support authenticated ChatGPT access. No paid model API, Redis, S3, PostgreSQL, automatic person recognition or visual timeline is required.

Native tracking: [GitHub milestones](https://github.com/rafaelpivato/fita/milestones). DevStack's project application HTTPS ingress is an external dependency for real remote MCP connectivity; local application development and tests should remain portable.

## M0 — Connectivity & Foundation
- Initialize the MIT monorepo, Django API, React/TypeScript frontend, SQLite with local persistent storage, Huey, Docker Compose and GitHub Actions.
- Establish the shared domain and separate web, MCP and worker containers.
- Implement single-owner authentication (master password for web access; compatible authenticated MCP connection).
- Validate the DevStack Active Project Runtime lifecycle and project ingress using a real ChatGPT MCP connection, including an image result. No managed-service dependency.
- Enable low-resolution development profiles, synthetic media fixtures, and CI for lint/type checks, tests and builds.

**Acceptance:** the stack starts in the Active Project Runtime, persists data over restart, and ChatGPT can authenticate, discover and call an MCP tool that returns an image. Track the external DevStack reverse-proxy dependency separately.

## M1 — First Composition
- Introduce collections, projects, source assets, compositions, versioned edits, renditions and durable jobs.
- Upload at least two video files and preserve both originals.
- Register a basic multi-source composition via MCP; process it asynchronously using the worker and FFmpeg.
- Render and play the result via the web interface, with lightweight development settings.
- Ensure deterministic validation of segment references and source/output timestamps.

**Acceptance:** a real or synthetic two-source video is uploaded, composed via MCP, rendered by the worker and played in the browser.

## M2 — Media Intelligence
- Automatically extract metadata and transcribe source audio locally.
- Detect silences and scene changes; extract representative timestamped frames and lightweight previews.
- Provide versioned asset analysis and bounded frame retrieval via MCP.
- Reconcile interrupted jobs and retry safely without modifying originals.

**Acceptance:** uploading media automatically prepares a usable transcript, silences, scenes, frames and preview that ChatGPT can query.

## M3 — Editorial Workflow
- Extend versioned composition recipes with content-driven cuts, fades, zoom and captions.
- Preserve correct mapping across multiple source videos and edited output time.
- Support preview review, successive edit revisions and explicit final export.
- Keep execution deterministic and validate recipe parameters.

**Acceptance:** ChatGPT can propose and revise a real multi-source edit based on analysis, and Fita can preview/export it with the required effects and captions.

## M4 — Audio & Music
- Add an authorized local music library and optional background music track.
- Support volume, fades, clipping/looping when appropriate and deterministic integration with the composition's original speech/audio.
- Keep the data model extensible without requiring a general multi-track audio editor.

**Acceptance:** an authorized music asset can be added as a background track and correctly rendered alongside the source audio.

## M5 — Media Management
- Refine collection/project organization and media reuse.
- Expose configurable analysis, preview and final-output resolution/frame-rate settings; start with low-resource profiles and support common HD output.
- Improve job progress, recovery, cancellation, error reporting and storage management.
- Keep web workflows usable from phone and Chromebook, without requiring a visual timeline.

**Acceptance:** the owner can organize/reuse media, configure rendering profiles, manage interrupted jobs and operate the library and exports reliably.

## M6 — Music Catalog
- Bundle a small catalog of original instrumental tracks (rhythmic, upbeat, calm, suspenseful, neutral), playable without external downloads or paid runtime API calls.
- Show provenance and usage information before owner-approved import; preserve original bytes and reuse by catalog identity.
- Search the catalog and library by name, mood, tags or metadata; track BPM where verified. Preserve existing uploaded tracks.
- Expose catalog search and approved import through authenticated web and MCP. Do not assign audio automatically to a project.

**Acceptance:** a phone-first owner can preview and authorize a bundled track, then ChatGPT can find and reuse its music ID across projects. Imports are idempotent, auditable, offline and compatible with existing recipes.

## M7 — Audiovisual Intelligence

**Architecture principle:** audiovisual detection and indexing run in the local preprocessing pipeline, independently of GPT, MCP clients, paid inference APIs or external video-analysis services. MCP exposes the already-computed evidence for editorial review; GPT is an optional creative decision-maker, not a dependency of media analysis.

- Extend the existing asynchronous source preprocessing job (Django/Huey) with CPU-friendly, configurable detectors. Start by evaluating OpenCV/frame differences and optical flow for motion intensity, abrupt changes, and camera-versus-subject movement. Evaluate local face and pose landmarks (e.g. MediaPipe) for facial-expression changes, gestures, posture changes, and subject framing; do not identify people or infer emotions. Include image sharpness/blur and framing signals.
- Extend local audio analysis with acoustic peaks/transients and candidates for laughter or other salient sounds when reliable. Reuse existing speech transcription, silence intervals and scene changes. Analyze authorized music locally for tempo and beat/onset timestamps (e.g. evaluate Librosa) so cuts can be rhythm-aligned. The suggested libraries are candidates to benchmark, not mandatory runtime dependencies.
- Persist a versioned audiovisual index with timestamped events and intervals in original-media time, detector/type, intensity or confidence scores, provenance and references to representative frames/short previews. Rank and deduplicate bounded candidates for visually interesting moments (reaction inserts, gestures, fast motion, facial changes), without treating a detector score as a semantic certainty.
- Run analysis automatically on import/preprocessing or on explicit reanalysis; cache/reuse results based on immutable media identity and analysis profile/version where practical. Preserve old analysis versions, original media, retries, job progress and configurable sampling/resolution. Measure CPU time and memory; degrade gracefully, report unavailable detectors and permit selective reanalysis. Avoid unnecessary GPU or generative-model requirements.
- Expose read-only, bounded MCP queries to list available analysis results, filter/rank candidate events by type, time range and score, retrieve representative timestamped frames/short previews, and obtain beat timestamps. Expose explicit queue/retry operations where appropriate; do not send full videos to GPT by default.
- Separate detection from editorial policy: local rule-based selection can propose simple highlights or beat-aligned cuts from the index, while an optional MCP agent can review evidence and make creative decisions. Preserve the existing deterministic versioned composition and render workflow. Keep manual review and correction available; no automatic composition is a prerequisite for preprocessing.

**Acceptance:** with GPT and external inference APIs unavailable, importing several real source videos triggers a local analysis job that produces and persists useful, timestamped motion/gesture/expression-change, visual-quality and audio-salience candidates (with known detector limitations), plus beat/onset candidates for an authorized track. On reconnect, an MCP client can query ranked/filtered evidence and inspect representative frames or short previews without analyzing entire videos externally, then propose and render a less-random or rhythm-aligned montage. Verify reanalysis/versioning, bounded performance and degraded detector behavior with controlled fixtures and real samples; originals stay immutable.

## M8 — Audio Processing
- Add configurable local noise reduction for original recordings, targeting stationary background noise with conservative defaults and per-segment or source overrides. Keep unprocessed originals and offer an off setting and preview.
- Add speech loudness analysis and normalization across different recordings, optional compression and peak limiting without clipping or excessive pumping.
- Add automatic music ducking based on speech activity or timing, with adjustable depth and attack/release, while preserving manual per-segment source gain, gain keyframes, and multiple independently placed music cues from M6.
- Freeze audio processing settings and their local evidence in versioned recipes; use the same timing and mix behavior in preview and export. Generate a single requested preview, without mandatory A/B comparison or intermediate approval. Only revise and re-render on request. Expose treatment recommendations, analysis and the frozen mix over MCP.

**Acceptance:** preview and export real or diagnostic multi-source compositions with audibly reduced background noise, consistent speech levels, and music that lowers during speech and recovers smoothly, without overwriting the original or corrupting synchronization.

## M9 — Advanced Editorial Tools
- Support immutable segment speed changes, slow motion, freeze frames and speed ramps with explicit, reliable source-to-output time mapping (bounded stepped ramps in M9).
- Add aspect-ratio and crop controls, including optional evidence-based static subject framing suggestions for portrait or landscape delivery, with manual override; no face tracking or identity recognition required.
- Expand caption styling, positioning, word emphasis and useful text animation/overlays with readable mobile defaults.
- Add independent audio/video transitions and J/L cuts for natural speech over visual inserts; expand practical visual transitions and per-segment color/exposure, contrast, saturation, temperature and sharpness controls.
- Keep the recipe, analysis, preview/export and MCP contracts explicit and deterministic. Validate sync, frame timing and backwards compatibility before the interface redesign.

**Acceptance:** produce and revise a multi-source social-media edit with controlled framing, speed, speech-over-insert transitions, legible caption styling and basic visual correction through MCP, then preview/export it with correct timing.

## M10 — Project review and GPT editing via MCP

- Projects bring together originals, compositions, immutable versions, previews and exports. The latest edit appears first. Library, Activity and Settings have their own screens.
- GPT interprets editing requests using local evidence. Follow-up changes create new versions within the existing composition. An independent video starts a separate composition.
- Open the exact version from the private MCP review link. Keep playback pinned while another version renders. Inspect the saved source cuts, effects, captions, dialogue and music through a read-only seekable sequence.
- Support phone and Chromebook navigation with keyboard controls, labels, focus indicators and explicit status text. Keep original media immutable, local rendering intact and job recovery accessible.

Manual timeline authoring and embedded AI are outside this milestone. Keep all delivery PRs on [M10](https://github.com/rafaelpivato/fita/milestone/11) and reference [#14](https://github.com/rafaelpivato/fita/issues/14).

**Acceptance** — Open the HELLO Remix link, inspect the second greeting, request a mix change in ChatGPT, review the next version and download the final MP4 while retaining the earlier preview. Repeat with legacy compositions and verify the flow from a phone and a Chromebook.
