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
