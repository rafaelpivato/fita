import json
from django.conf import settings
from django.db import connection
from django.http import FileResponse, HttpResponse, JsonResponse, Http404
from django.middleware.csrf import get_token
from django.views.decorators.http import require_GET, require_POST
from django.views.decorators.csrf import ensure_csrf_cookie
from . import security, jobs
from .models import Job

def _owner(request):
    return request.session.get("owner") is True and security.initialized()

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
    return JsonResponse({"initialized":security.initialized(),"authenticated":_owner(request),
                        "csrf":get_token(request)})

@require_POST
def setup(request):
    if not _private_view(request) or security.initialized():
        return JsonResponse({"error":"Setup unavailable"},status=409)
    password = _body(request).get("password")
    if not security.setup(password):
        return JsonResponse({"error":"Use a password of 12–256 characters."},status=400)
    request.session.cycle_key()
    request.session["owner"] = True
    return JsonResponse({"authenticated":True})

@require_POST
def login(request):
    if not security.authenticate(_body(request).get("password")):
        return JsonResponse({"error":"Invalid password or temporarily locked."},status=403)
    request.session.cycle_key()
    request.session["owner"] = True
    return JsonResponse({"authenticated":True})

@require_POST
def logout(request):
    request.session.flush()
    return JsonResponse({"authenticated":False})

def _not_auth():
    return JsonResponse({"error":"Authentication required"},status=401)

@require_GET
def status(request):
    if not _owner(request):
        return _not_auth()
    return JsonResponse({"milestone":"M0","processing":settings.PROCESSING,"jobs":jobs.list_jobs()})

@require_POST
def queue(request):
    if not _owner(request):
        return _not_auth()
    return JsonResponse(jobs.create_job(),status=202)

@require_GET
def artifact(request, identifier, name):
    if not _owner(request):
        return _not_auth()
    if name not in ("preview.mp4","frame.png") or not Job.objects.filter(pk=identifier,state=Job.State.SUCCEEDED).exists():
        raise Http404
    path=jobs.artifact_dir(identifier)/name
    if not path.is_file():
        raise Http404
    # M0 smoke preview is tiny. Full Range/large-file streaming is M1.
    return FileResponse(path.open("rb"),content_type="video/mp4" if name.endswith(".mp4") else "image/png")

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
