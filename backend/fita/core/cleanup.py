"""Explicit, reviewed media cleanup. Never scan/delete arbitrary filesystem paths."""
import hashlib
import json
import shutil

from django.conf import settings
from django.db import transaction
from django.db.models import Q

from . import jobs, media, storage
from .models import (AssetAnalysis, Collection, Composition, EditVersion, Job,
                     MusicAnalysis, MusicAsset, PendingMediaCleanup, Project,
                     Rendition, SourceAsset)

SELECTORS = {
    "collection_ids": Collection, "project_ids": Project, "source_ids": SourceAsset,
    "music_ids": MusicAsset, "job_ids": Job, "pending_ids": PendingMediaCleanup,
}
DIRECTORIES = {"sources": SourceAsset, "music": MusicAsset, "jobs": Job}


def _ids(rows):
    return sorted(str(x) for x in rows.values_list("pk", flat=True))


def _selected(selection):
    if not isinstance(selection, dict) or set(selection) - SELECTORS.keys():
        raise media.MediaError("Invalid cleanup selection")
    result = {}
    for key, model in SELECTORS.items():
        values = selection.get(key, [])
        if not isinstance(values, list) or len(values) > 100:
            raise media.MediaError("Use at most 100 explicit IDs per selection category")
        ids = sorted({str(media._uuid(x)) for x in values})
        if model.objects.filter(pk__in=ids).count() != len(ids):
            raise media.MediaError(f"Some {key} no longer exist; refresh your selection")
        result[key] = ids
    if not any(result.values()):
        raise media.MediaError("Select at least one explicit media or job ID")
    return result


def _paths(kind, identifier):
    # A fixed server-generated directory only. Never follow a redirected parent.
    if kind not in DIRECTORIES:
        raise media.MediaError("Invalid cleanup directory kind")
    root = settings.DATA_DIR / kind
    if root.is_symlink():
        raise media.MediaError("Cleanup directory parent is a symlink; inspect storage")
    path = root / str(media._uuid(identifier))
    return [path, path.with_name(path.name + ".tmp")] if kind == "jobs" else [path]


def _estimate(kind, identifier):
    return sum(storage._bytes(path) for path in _paths(kind, identifier))


def _job_entry(row):
    return {"id": str(row.pk), "kind": row.kind, "state": row.state,
            "updated_at": row.updated_at.isoformat(),
            "artifacts_purged": row.artifacts_purged_at is not None,
            "estimated_bytes": _estimate("jobs", row.pk)}


def _references(value):
    """Collect typed recipe references, including independent dialogue and frozen evidence."""
    if isinstance(value, dict):
        for key, item in value.items():
            if key in ("source_id", "music_id", "analysis_id") and isinstance(item, str):
                yield key, item
            elif isinstance(item, (dict, list)):
                yield from _references(item)
    elif isinstance(value, list):
        for item in value:
            yield from _references(item)


def _edit_references(exclude_ids=()):
    for edit in EditVersion.objects.exclude(pk__in=exclude_ids).values(
            "id", "composition_id", "number", "segments", "audio", "audio_processing").iterator():
        refs = set(_references([edit["segments"], edit["audio"], edit["audio_processing"]]))
        yield {"edit_id": str(edit["id"]), "composition_id": str(edit["composition_id"]),
               "version": edit["number"]}, refs


def _purgeable(row):
    return (row.state in jobs.TERMINAL and not row.artifacts_purged_at
            and not (row.kind == "source_analysis" and row.state == Job.State.SUCCEEDED))


def _pending_entry(row):
    return {"id": str(row.pk), "kind": row.kind, "target_id": str(row.target_id),
            "estimated_bytes": _estimate(row.kind, row.target_id)}


def candidates(kind, offset=0, limit=50):
    """Advisory list. A fresh plan is required before making any changes."""
    if type(offset) is not int or type(limit) is not int or not 0 <= offset <= 10000 or not 1 <= limit <= 100:
        raise media.MediaError("Use offset 0–10000 and limit 1–100")
    if kind == "jobs":
        rows = Job.objects.filter(state__in=jobs.TERMINAL, artifacts_purged_at__isnull=True).exclude(
            kind="source_analysis", state=Job.State.SUCCEEDED).order_by("-created_at", "id")
        entries = []
        for row in rows[offset:offset+limit+1]:
            item = _job_entry(row)
            details = jobs.serialize(row)
            item.update(recommended=row.state != Job.State.SUCCEEDED or row.kind == "synthetic_smoke",
                        project_id=details["project_id"], source_name=details["source_name"],
                        rendition=details["rendition"])
            entries.append(item)
    elif kind == "pending":
        entries = [_pending_entry(row) for row in PendingMediaCleanup.objects.order_by("created_at", "id")[offset:offset+limit+1]]
    elif kind in ("sources", "music"):
        used = set().union(*(refs for _, refs in _edit_references()))
        if kind == "sources":
            referenced = {v for k, v in used if k == "source_id"}
            referenced.update(str(v) for v in AssetAnalysis.objects.filter(
                pk__in=[v for k, v in used if k == "analysis_id"]).values_list("source_id", flat=True))
            rows = SourceAsset.objects.exclude(pk__in=referenced).exclude(
                reuses__isnull=False).exclude(analyses__job__state__in=jobs.ACTIVE).distinct().order_by("-created_at", "id")
        else:
            rows = MusicAsset.objects.exclude(pk__in=[v for k, v in used if k == "music_id"]).exclude(
                analyses__job__state__in=jobs.ACTIVE).distinct().order_by("-created_at", "id")
        entries = []
        for row in rows[offset:offset+limit+1]:
            item = {"id": str(row.pk), "name": row.name, "size_bytes": row.size_bytes}
            if kind == "sources":
                item.update(project_id=str(row.project_id), reused=bool(row.original_asset_id),
                            estimated_original_bytes=0 if row.original_asset_id else _estimate(kind, row.pk))
            else:
                item["estimated_original_bytes"] = _estimate(kind, row.pk)
            entries.append(item)
    else:
        raise media.MediaError("Choose jobs, sources, music or pending")
    return {"kind": kind, "items": entries[:limit],
            "next_offset": offset+limit if len(entries) > limit else None}


def _plan(selection):
    selected = _selected(selection)
    collections = Collection.objects.filter(pk__in=selected["collection_ids"])
    projects = Project.objects.filter(Q(pk__in=selected["project_ids"]) | Q(collection__in=collections))
    sources = SourceAsset.objects.filter(Q(pk__in=selected["source_ids"]) | Q(project__in=projects))
    compositions = Composition.objects.filter(project__in=projects)
    edits = EditVersion.objects.filter(composition__in=compositions)
    renditions = Rendition.objects.filter(edit__in=edits)
    analyses = AssetAnalysis.objects.filter(source__in=sources)
    music = MusicAsset.objects.filter(pk__in=selected["music_ids"])
    music_analyses = MusicAnalysis.objects.filter(music__in=music)
    deleted_jobs = Job.objects.filter(Q(rendition__in=renditions) | Q(analysis__in=analyses) |
                                     Q(music_analysis__in=music_analyses))
    delete = {key: _ids(rows) for key, rows in (
        ("collections", collections), ("projects", projects), ("sources", sources),
        ("compositions", compositions), ("edit_versions", edits), ("renditions", renditions),
        ("source_analyses", analyses), ("music", music), ("music_analyses", music_analyses),
        ("jobs", deleted_jobs))}
    blockers = []
    for alias in SourceAsset.objects.filter(original_asset__in=sources).exclude(pk__in=sources).order_by("id"):
        blockers.append({"reason": "shared_original", "source_id": str(alias.original_asset_id),
                         "reference_id": str(alias.pk), "project_id": str(alias.project_id)})
    removing = ({("source_id", x) for x in delete["sources"]} |
                {("music_id", x) for x in delete["music"]} |
                {("analysis_id", x) for x in delete["source_analyses"]})
    if removing:
        for edit, refs in _edit_references(delete["edit_versions"]):
            for key, value in sorted(refs & removing):
                blockers.append({"reason": "retained_edit_reference", **edit, key: value})
    deleted_job_entries = [_job_entry(row) for row in deleted_jobs.order_by("id")]
    purges = []
    for row in Job.objects.filter(pk__in=selected["job_ids"]).exclude(pk__in=deleted_jobs).order_by("id"):
        if not _purgeable(row):
            blockers.append({"reason": "job_not_purgeable", "job_id": str(row.pk), "state": row.state})
        purges.append(_job_entry(row))
    for entry in deleted_job_entries:
        if entry["state"] not in jobs.TERMINAL:
            blockers.append({"reason": "active_job", "job_id": entry["id"], "state": entry["state"]})
    files = [{"kind": kind, "target_id": identifier, "estimated_bytes": _estimate(kind, identifier)}
             for kind, identifiers in (
                 ("sources", _ids(sources.filter(original_asset__isnull=True))),
                 ("music", delete["music"]), ("jobs", delete["jobs"]))
             for identifier in identifiers]
    pending = [_pending_entry(row) for row in PendingMediaCleanup.objects.filter(
        pk__in=selected["pending_ids"]).order_by("id")]
    names = {key: [{"id": str(row.pk), "name": row.name} for row in rows.order_by("id")]
             for key, rows in (("collections", collections), ("projects", projects),
                               ("sources", sources), ("music", music), ("compositions", compositions))}
    result = {"selection": selected, "delete": delete, "names": names,
              "counts": {key: len(ids) for key, ids in delete.items()},
              "delete_jobs": deleted_job_entries, "purge_jobs": purges, "files": files,
              "pending": pending, "blockers": sorted(blockers, key=lambda b: json.dumps(b, sort_keys=True)),
              "estimated_bytes": sum(x["estimated_bytes"] for x in files+purges+pending)}
    # Scope and current dependencies are rechecked under SQLite IMMEDIATE
    # transaction before execution; the digest is a revision, not authorization.
    result["revision"] = hashlib.sha256(json.dumps(result, sort_keys=True).encode()).hexdigest()
    return result


@transaction.atomic
def preview(selection):
    return _plan(selection)


def _remove_directory(path):
    if path.is_symlink():
        path.unlink()
    elif path.exists():
        shutil.rmtree(path)


@transaction.atomic
def _finish_pending(identifier):
    row = PendingMediaCleanup.objects.filter(pk=identifier).first()
    if not row:
        return True
    try:
        if DIRECTORIES[row.kind].objects.filter(pk=row.target_id).exists():
            return False
        for path in _paths(row.kind, row.target_id):
            _remove_directory(path)
    except (OSError, media.MediaError):
        return False
    row.delete()
    return True


@transaction.atomic
def _purge_entry(entry):
    row = Job.objects.filter(pk=entry["id"]).first()
    if not row or _job_entry(row) != entry or not _purgeable(row):
        return False
    try:
        jobs.purge(row.pk)
    except media.MediaError:
        return False
    return True


def apply(selection, revision, confirm=False):
    if confirm is not True:
        raise media.MediaError("Explicit owner confirmation of the preview is required")
    # Commit metadata first. A failed or interrupted filesystem removal leaves
    # a durable, retryable tombstone, not a broken retained edit or original.
    with transaction.atomic(durable=True):
        plan = _plan(selection)
        if revision != plan["revision"]:
            raise media.MediaError("Cleanup plan changed; preview again before confirming")
        if plan["blockers"]:
            raise media.MediaError("Cleanup blocked by active jobs or retained media references")
        delete = plan["delete"]
        pending = [x["id"] for x in plan["pending"]]
        for item in plan["files"]:
            row, _ = PendingMediaCleanup.objects.get_or_create(kind=item["kind"], target_id=item["target_id"])
            pending.append(str(row.pk))
        for key, model in (("jobs", Job), ("renditions", Rendition), ("edit_versions", EditVersion),
                           ("compositions", Composition), ("source_analyses", AssetAnalysis),
                           ("music_analyses", MusicAnalysis), ("music", MusicAsset)):
            model.objects.filter(pk__in=delete[key]).delete()
        # PROTECT requires deleting reuses before the originals they point at.
        SourceAsset.objects.filter(pk__in=delete["sources"], original_asset__isnull=False).delete()
        SourceAsset.objects.filter(pk__in=delete["sources"]).delete()
        Project.objects.filter(pk__in=delete["projects"]).delete()
        Collection.objects.filter(pk__in=delete["collections"]).delete()
    pending_failed = [identifier for identifier in pending if not _finish_pending(identifier)]
    purged, purge_failed = [], []
    for entry in plan["purge_jobs"]:
        (purged if _purge_entry(entry) else purge_failed).append(entry["id"])
    return {"status": "partial" if pending_failed or purge_failed else "completed",
            "deleted_counts": plan["counts"], "deleted": delete, "purged_jobs": purged,
            "purge_failed_jobs": purge_failed, "pending_cleanup_ids": pending_failed,
            "estimated_bytes": plan["estimated_bytes"]}
