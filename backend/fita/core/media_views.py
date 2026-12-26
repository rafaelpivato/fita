"""Private authenticated M1 endpoints, including bounded asynchronous range reads."""
import asyncio
import json
import re

from django.conf import settings
from django.http import Http404, HttpResponse, JsonResponse, StreamingHttpResponse
from django.utils.http import content_disposition_header
from django.views.decorators.http import require_http_methods, require_GET, require_POST
from . import jobs, media, review
from .models import Job, SourceAsset
from .views import _authenticated, _body, _not_auth

RANGE = re.compile(r"bytes=(\d*)-(\d*)\Z")


def _error(exc):
    return JsonResponse({"error": str(exc)}, status=400)


@require_http_methods(["GET", "POST"])
def collections(request):
    if not _authenticated(request):
        return _not_auth()
    if request.method == "GET":
        return JsonResponse({"collections": media.collections(limit=None)})
    try:
        return JsonResponse(media.create_collection(_body(request).get("name")), status=201)
    except media.MediaError as exc:
        return _error(exc)


@require_http_methods(["GET", "POST"])
def projects(request):
    if not _authenticated(request):
        return _not_auth()
    if request.method == "GET":
        return JsonResponse({"projects": media.projects(limit=None)})
    try:
        payload = _body(request)
        return JsonResponse(media.create_project(payload.get("collection_id"), payload.get("name"),
                                                 payload.get("transcription_language", "auto")), status=201)
    except media.MediaError as exc:
        return _error(exc)


@require_GET
def project(request, identifier):
    if not _authenticated(request):
        return _not_auth()
    try:
        return JsonResponse(review.project_detail(identifier))
    except media.MediaError as exc:
        return _error(exc)


@require_GET
def versions(request, identifier):
    if not _authenticated(request):
        return _not_auth()
    try:
        return JsonResponse(review.versions(identifier), headers={"Cache-Control": "private, no-store"})
    except media.MediaError as exc:
        return _error(exc)


@require_POST
def upload(request, identifier):
    if not _authenticated(request):
        return _not_auth()
    try:
        # A small allowance covers multipart headers without buffering the media.
        if int(request.META.get("CONTENT_LENGTH") or 0) > settings.MAX_UPLOAD_BYTES + 65536:
            raise media.MediaError("Upload exceeds limit")
        if len(request.FILES.getlist("file")) != 1 or len(request.FILES) != 1:
            raise media.MediaError("Upload one video at a time")
        return JsonResponse(media.import_source(identifier, request.FILES["file"]), status=201)
    except (media.MediaError, ValueError) as exc:
        return _error(exc)


def _range(value, size):
    if not value:
        return 0, size - 1, False
    match = RANGE.fullmatch(value)
    if not match or len(value) > 100:
        raise ValueError
    start, end = match.groups()
    if not start:
        if not end or int(end) <= 0:
            raise ValueError
        start, end = max(0, size - int(end)), size - 1
    else:
        start, end = int(start), min(size - 1, int(end)) if end else size - 1
        if start >= size or start > end:
            raise ValueError
    return start, end, True


def serve_media(request, path, mime, filename=None):
    if not path.is_file():
        raise Http404
    size = path.stat().st_size
    if size == 0:
        raise Http404
    headers = {"Accept-Ranges": "bytes", "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"}
    try:
        start, end, partial = _range(request.headers.get("Range"), size)
    except ValueError:
        return HttpResponse(status=416, headers={**headers, "Content-Range": f"bytes */{size}"})
    length = end - start + 1
    headers["Content-Length"] = str(length)
    if partial:
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
    if filename:
        headers["Content-Disposition"] = content_disposition_header(request.GET.get("download") == "1", filename)

    async def chunks():
        # Django ASGI can consume this iterator without buffering the whole file.
        with path.open("rb") as source:
            source.seek(start)
            remaining = length
            while remaining:
                chunk = await asyncio.to_thread(source.read, min(256 * 1024, remaining))
                if not chunk:
                    break
                remaining -= len(chunk)
                yield chunk

    if request.method == "HEAD":
        return HttpResponse(status=206 if partial else 200, content_type=mime, headers=headers)
    return StreamingHttpResponse(chunks(), status=206 if partial else 200, content_type=mime, headers=headers)


@require_http_methods(["GET", "HEAD"])
def original(request, identifier):
    if not _authenticated(request):
        return _not_auth()
    try:
        source = SourceAsset.objects.get(pk=identifier)
    except SourceAsset.DoesNotExist:
        raise Http404 from None
    return serve_media(request, media.source_path(source.id), source.mime_type, source.name)


@require_http_methods(["GET", "HEAD"])
def thumbnail(request, identifier):
    if not _authenticated(request):
        return _not_auth()
    # A newer analysis might still be running or have lost its files.
    candidates = Job.objects.filter(analysis__source_id=identifier, state=Job.State.SUCCEEDED,
                                    artifacts_purged_at__isnull=True).order_by("-analysis__number")
    for job_id in candidates.values_list("pk", flat=True):
        try:
            return serve_media(request, jobs.artifact_dir(job_id) / "frame-000.png", "image/png")
        except (Http404, FileNotFoundError):
            continue
    raise Http404


@require_POST
def export_edit(request, identifier):
    if not _authenticated(request):
        return _not_auth()
    try:
        return JsonResponse(media.queue_rendition(identifier, "export"), status=202)
    except media.MediaError as exc:
        return _error(exc)


@require_http_methods(["GET", "POST"])
def music_library(request):
    from . import catalog, music
    if not _authenticated(request):
        return _not_auth()
    try:
        if request.method == "GET":
            return JsonResponse({"music": music.library(request.GET.get("q", ""), request.GET.get("mood", ""))})
        if int(request.META.get("CONTENT_LENGTH") or 0) > settings.MAX_UPLOAD_BYTES + 65536:
            raise media.MediaError("Audio upload exceeds limit")
        if len(request.FILES.getlist("file")) != 1 or len(request.FILES) != 1:
            raise media.MediaError("Upload one audio file at a time")
        metadata = catalog.owner_metadata(json.loads(request.POST.get("metadata", "{}")))
        return JsonResponse(music.import_audio(request.FILES["file"], request.POST.get("authorized") == "true", metadata), status=201)
    except (media.MediaError, ValueError) as exc:
        return _error(exc)


@require_http_methods(["GET", "HEAD"])
def music_original(request, identifier):
    from . import music
    from .models import MusicAsset
    if not _authenticated(request):
        return _not_auth()
    try:
        asset = MusicAsset.objects.get(pk=identifier)
    except MusicAsset.DoesNotExist:
        raise Http404 from None
    return serve_media(request, music.path(asset.id), asset.mime_type, asset.name)

@require_GET
def music_catalog(request):
    from . import catalog
    if not _authenticated(request):
        return _not_auth()
    try:
        return JsonResponse({"tracks": catalog.listing(request.GET.get("q", ""), request.GET.get("mood", ""))})
    except media.MediaError as exc:
        return _error(exc)


@require_http_methods(["GET", "HEAD"])
def catalog_preview(request, identifier):
    from . import catalog
    if not _authenticated(request):
        return _not_auth()
    try:
        entry = catalog.find(identifier)
    except media.MediaError:
        raise Http404 from None
    return serve_media(request, catalog.file_for(entry), "audio/mpeg")


@require_POST
def catalog_import(request, identifier):
    from . import catalog
    if not _authenticated(request):
        return _not_auth()
    try:
        return JsonResponse(catalog.import_track(identifier, _body(request).get("authorized")), status=201)
    except media.MediaError as exc:
        return _error(exc)
