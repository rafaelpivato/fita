"""Authenticated media management; mutations use Django's CSRF protection."""
from django.http import JsonResponse
from django.views.decorators.http import require_GET, require_POST, require_http_methods

from . import configuration, jobs, media, storage
from .views import _authenticated, _body, _not_auth


def managed(fn):
    from functools import wraps
    @wraps(fn)
    def view(request, *args, **kwargs):
        if not _authenticated(request):
            return _not_auth()
        try:
            return fn(request, *args, **kwargs)
        except media.MediaError as exc:
            return JsonResponse({"error": str(exc)}, status=400)
    return view


@require_POST
@managed
def rename_collection(request, identifier):
    return JsonResponse(media.rename_collection(identifier, _body(request).get("name")))


@require_POST
@managed
def update_project(request, identifier):
    data = _body(request)
    return JsonResponse(media.update_project(identifier, data.get("name"), data.get("collection_id"),
                                             data.get("transcription_language")))


@require_POST
@managed
def reuse_source(request, identifier):
    return JsonResponse(media.reuse_source(identifier, _body(request).get("source_id")), status=201)


@require_http_methods(["GET", "POST"])
@managed
def profiles(request):
    return JsonResponse({"processing": configuration.update(_body(request)) if request.method == "POST" else configuration.processing()})


@require_POST
@managed
def reset_profiles(request):
    return JsonResponse({"processing": configuration.reset()})


@require_GET
@managed
def storage_report(request):
    return JsonResponse(storage.report())


@require_GET
@managed
def job_detail(request, identifier):
    return JsonResponse(jobs.get_job(identifier))


@require_POST
@managed
def manage_job(request, identifier):
    data = _body(request)
    action = data.get("action")
    if action == "cancel":
        return JsonResponse(jobs.cancel(identifier))
    if action == "retry":
        return JsonResponse(jobs.retry(identifier), status=202)
    if action == "purge" and data.get("confirm") is True:
        return JsonResponse(jobs.purge(identifier))
    raise media.MediaError("Choose cancel, retry or explicitly confirm purge")


@require_POST
@managed
def preview_edit(request, identifier):
    return JsonResponse(media.queue_rendition(identifier), status=202)
