import json
from django.conf import settings
from django.contrib.auth import login as django_login, logout as django_logout
from django.contrib.auth.forms import UserCreationForm
from django.db import connection, transaction
from django.http import FileResponse, HttpResponse, JsonResponse, Http404
from django.middleware.csrf import get_token
from django.views.decorators.http import require_GET, require_POST, require_http_methods
from django.views.decorators.csrf import ensure_csrf_cookie
from . import security, jobs, configuration, media
from .models import Job

def _authenticated(request):
    return request.user.is_authenticated

def _body(request):
    try:
        value = json.loads(request.body)
        return value if isinstance(value, dict) else {}
    except (ValueError, UnicodeDecodeError):
        return {}

def _private_view(request):
    # External DevStack route for the web is private-only. No setup endpoint
    # exists in the public MCP service.
    return request.headers.get("X-Forwarded-Prefix", "") in ("", "/fita/web")

@require_GET
def health(request):
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")
    return JsonResponse({"status":"ok","service":"web"})

@require_GET
@ensure_csrf_cookie
def session(request):
    return JsonResponse({"initialized":security.initialized(),"authenticated":_authenticated(request),
                        "username":request.user.get_username() if _authenticated(request) else None,
                        "csrf":get_token(request)})

@require_POST
def setup(request):
    if not _private_view(request):
        return JsonResponse({"error":"Setup unavailable"},status=409)
    payload = _body(request)
    if any(not isinstance(payload.get(key), str) for key in ("username", "password", "password_confirmation")) or any(len(payload[key]) > 256 for key in ("password", "password_confirmation")):
        return JsonResponse({"error":"Provide a username and matching passwords of up to 256 characters."},status=400)
    with transaction.atomic():
        if security.initialized():
            return JsonResponse({"error":"Setup unavailable"},status=409)
        form = UserCreationForm({
            "username": payload.get("username"),
            "password1": payload.get("password"),
            "password2": payload.get("password_confirmation"),
        })
        if not form.is_valid():
            return JsonResponse({"error":" ".join(str(error) for errors in form.errors.values() for error in errors)},status=400)
        user = form.save(commit=False)
        user.is_staff = True
        user.is_superuser = True
        user.save()
    django_login(request, user, backend="django.contrib.auth.backends.ModelBackend")
    return JsonResponse({"authenticated":True})

@require_POST
def login(request):
    payload = _body(request)
    user = security.authenticate_user(payload.get("username"), payload.get("password"), request)
    if user is None:
        return JsonResponse({"error":"Invalid credentials or temporarily locked."},status=403)
    django_login(request, user)
    return JsonResponse({"authenticated":True})

@require_POST
def logout(request):
    django_logout(request)
    return JsonResponse({"authenticated":False})

def _not_auth():
    return JsonResponse({"error":"Authentication required"},status=401)

@require_GET
def status(request):
    if not _authenticated(request):
        return _not_auth()
    return JsonResponse({"milestone":"M10","processing":configuration.processing(),"jobs":jobs.list_jobs()})

@require_http_methods(["GET","POST"])
def queue(request):
    if not _authenticated(request):
        return _not_auth()
    try:
        if request.method == "GET":
            return JsonResponse({"jobs":jobs.list_jobs(int(request.GET.get("offset",0)),int(request.GET.get("limit",20)))})
        return JsonResponse(jobs.create_job(),status=202)
    except (ValueError, media.MediaError) as exc:
        return JsonResponse({"error":str(exc)},status=400)

@require_http_methods(["GET", "HEAD"])
def artifact(request, identifier, name):
    if not _authenticated(request):
        return _not_auth()
    if name not in ("preview.mp4","frame.png","export.mp4") or not Job.objects.filter(pk=identifier,state=Job.State.SUCCEEDED,artifacts_purged_at__isnull=True).exists():
        raise Http404
    path=jobs.artifact_dir(identifier)/name
    if not path.is_file():
        raise Http404
    from .media_views import serve_media
    return serve_media(request, path, "video/mp4" if name.endswith(".mp4") else "image/png", name)

@require_GET
def index(request):
    path = settings.FRONTEND_DIR/"index.html"
    if not path.is_file():
        return HttpResponse("Frontend build unavailable",status=503)
    prefix = request.headers.get("X-Forwarded-Prefix","")
    if prefix not in ("","/fita/web"):
        return HttpResponse(status=400)
    markup=path.read_text().replace("<head>",f'<head><base href="{prefix}/">',1)
    return HttpResponse(markup,content_type="text/html")

@require_GET
def static_asset(request, name):
    base=(settings.FRONTEND_DIR/"assets").resolve()
    path=(base/name).resolve()
    if not path.is_relative_to(base) or not path.is_file():
        raise Http404
    return FileResponse(path.open("rb"))
