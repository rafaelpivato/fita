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
- Expand local source analysis with timestamped motion intensity, gesture/posture changes and facial-expression change candidates where practical. Distinguish camera movement from subject activity when possible; do not require person identification or emotion inference.
- Rank bounded candidate moments for reaction inserts, fast movements and visual highlights. Provide timestamps, confidence/score and representative frames or short previews via MCP for agent-assisted review rather than assuming every detected movement is editorially useful.
- Analyze authorized music locally for tempo and beat/onset candidates where reliable; expose timing via MCP and propose beat-aligned cuts without altering the original media.
- Version and cache analyses, keep CPU/resource costs bounded, and retain manual review and fallback paths when analysis is uncertain.

**Acceptance:** using several real source videos and an authorized track, ChatGPT can inspect, rank and select timestamped visual highlights, review candidate frames, and propose a montage with less random insert selection and optionally rhythm-aligned cuts. Processing remains local and originals immutable.

## M8 — Audio Processing
- Add configurable local noise reduction for original recordings, targeting stationary background noise with conservative defaults and per-segment or source overrides. Keep unprocessed originals and offer an off setting and preview.
- Add speech loudness analysis and normalization across different recordings, optional compression and peak limiting without clipping or excessive pumping.
- Add automatic music ducking based on speech activity or timing, with adjustable depth and attack/release, while preserving manual per-segment source gain, gain keyframes, and multiple independently placed music cues from M6.
- Freeze audio processing settings in versioned recipes and use the same timing and mix behavior in preview and export.

**Acceptance:** preview and export real or diagnostic multi-source compositions with audibly reduced background noise, consistent speech levels, and music that lowers during speech and recovers smoothly, without overwriting the original or corrupting synchronization.

## M9 — Advanced Editorial Tools
- Support immutable segment speed changes, slow motion, freeze frames and speed ramps with explicit, reliable source-to-output time mapping.
- Add aspect-ratio and crop controls, including optional subject-aware reframing for portrait or landscape delivery, with manual override; no identity recognition required.
- Expand caption styling, positioning, word emphasis and useful text animation/overlays with readable mobile defaults.
- Add independent audio/video transitions and J/L cuts for natural speech over visual inserts; expand practical visual transitions and per-segment color/exposure, contrast, saturation, temperature and sharpness controls.
- Keep the recipe, analysis, preview/export and MCP contracts explicit and deterministic. Validate sync, frame timing and backwards compatibility before the interface redesign.

**Acceptance:** produce and revise a multi-source social-media edit with controlled framing, speed, speech-over-insert transitions, legible caption styling and basic visual correction through MCP, then preview/export it with correct timing.

## M10 — Workspace & Editor Interface
- Replace the single long scrolling workspace with distinct, navigable views for collections/projects, source/media library, music, analysis, jobs/settings and composition editing.
- Build an editor workspace with a prominent player, composition/version selection, a practical visual timeline for ordered video segments and independently placed audio cues, and clear inspection/editing of relevant properties.
- Support visual selection and review of source highlights, direct controls for the M7–M9 capabilities, and preview/export progress without losing the current editing context.
- Prioritize a responsive phone/Chromebook-friendly layout, accessible labels and state indicators that do not rely solely on color. Preserve the MCP-first agent-assisted editing workflow, immutable originals and version history.

**Acceptance:** Rafael can navigate and edit a real project from a phone or Chromebook without the monolithic page, review agent-generated edits, inspect/revise segment and audio cue timing, and play/export an exact version using a clear, responsive workspace.
