# Fita

Self-hosted, AI-assisted video editing. Django / React / SQLite / Huey / FFmpeg.
See [ROADMAP.md](ROADMAP.md) for the approved milestones.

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
Uploads are bounded to 128 MiB per file by default; source duration is bounded to
10 minutes. Only the private web route accepts media file uploads.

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

M1 is not a finished editor: M2 adds source analysis and representative frames; effects, captions,
music and final export remain future milestones. A single worker processes bounded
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
2), and `FITA_TRANSCRIPTION_TIMEOUT` (default 900 seconds) are optional
configuration variables. Changing the settings does not alter older analysis
versions; use the retry tool to create a new version.

The web workspace displays each source's analysis status and its preview.
Through MCP, call `inspect_source_analysis` with a source ID,
`read_source_analysis` for scenes/silences/frames, `read_source_transcript`
for paginated speech segments, and `get_source_frame` for an indexed PNG.
`retry_source_analysis` creates a new version, preserving existing results.
Poll `list_jobs` for completion. All media artifacts remain on the workstation;
authenticated MCP access returns only requested analysis or frames.
