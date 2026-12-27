import os
import secrets
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("FITA_DATA_DIR", BASE_DIR.parent / ".data")).resolve()
DATA_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
FRONTEND_DIR = Path(os.environ.get("FITA_FRONTEND_DIR", BASE_DIR.parent / "frontend/dist"))
def _secret():
    configured = os.environ.get("FITA_SECRET_KEY")
    if configured:
        return configured
    path = DATA_DIR / "secret.key"
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return path.read_text().strip()
    with os.fdopen(fd, "w") as file:
        value = secrets.token_urlsafe(64)
        file.write(value)
    return value

SECRET_KEY = _secret()
DEBUG = False
ALLOWED_HOSTS = ["localhost", "127.0.0.1", "[::1]", ".ts.net", "web", "mcp", "testserver"]
ROOT_URLCONF = "fita.urls"
INSTALLED_APPS = ["django.contrib.auth", "django.contrib.contenttypes", "django.contrib.sessions", "fita.core", "huey.contrib.djhuey"]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
DATABASES = {"default": {
    "ENGINE": "django.db.backends.sqlite3",
    "NAME": DATA_DIR / "fita.sqlite3",
    "OPTIONS": {"timeout": 15, "transaction_mode": "IMMEDIATE", "init_command": "PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL;"},
}}
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 12}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
USE_TZ = True
TIME_ZONE = "UTC"
LANGUAGE_CODE = "en-us"
SESSION_COOKIE_NAME = "fita_session"
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_SECURE = os.environ.get("FITA_SECURE_COOKIES", "1") == "1"
CSRF_COOKIE_SECURE = SESSION_COOKIE_SECURE
CSRF_COOKIE_SAMESITE = "Lax"
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
# DevStack replaces forwarded headers at its trusted ingress; services have no published ports.
CSRF_TRUSTED_ORIGINS = ["https://*.ts.net:10000", "https://*.ts.net"]
DATA_UPLOAD_MAX_MEMORY_SIZE = 64 * 1024
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "no-referrer"
X_FRAME_OPTIONS = "DENY"
HUEY = {
    "huey_class": "huey.SqliteHuey",
    "name": "fita",
    "filename": str(DATA_DIR / "queue.sqlite3"),
    "immediate": False,
    "consumer": {"workers": 1, "worker_type": "thread", "periodic": True},
}
def _setting(name, default, lo, hi):
    value = int(os.environ.get(name, str(default)))
    if not lo <= value <= hi:
        raise ValueError(f"{name} outside supported range")
    return value
PROCESSING = {
    "preview_width": _setting("FITA_PREVIEW_WIDTH", 180, 64, 1920),
    "preview_height": _setting("FITA_PREVIEW_HEIGHT", 320, 64, 1920),
    "preview_fps": _setting("FITA_PREVIEW_FPS", 8, 1, 30),
    "export_width": _setting("FITA_EXPORT_WIDTH", 360, 64, 1920),
    "export_height": _setting("FITA_EXPORT_HEIGHT", 640, 64, 1920),
    "export_fps": _setting("FITA_EXPORT_FPS", 12, 1, 30),
}
if any(PROCESSING[x] % 2 for x in ("preview_width", "preview_height", "export_width", "export_height")):
    raise ValueError("Video dimensions must be even")

# The private DevStack web route allows 1 GiB plus multipart overhead.
# Keep the file limit below its request-body limit; the public MCP limit is unchanged.
MAX_UPLOAD_BYTES = _setting("FITA_MAX_UPLOAD_BYTES", 1024**3, 1024, 1024**3)
MAX_SOURCE_MS = _setting("FITA_MAX_SOURCE_MS", 3_600_000, 1000, 3_600_000)
MAX_COMPOSITION_MS = _setting("FITA_MAX_COMPOSITION_MS", 120_000, 1000, 120_000)
MAX_SEGMENTS = 16
# Always spool multipart video files to disk rather than buffering them in RAM.
FILE_UPLOAD_MAX_MEMORY_SIZE = 0

# M2 local CPU transcription. Model weights are cached in the persistent volume;
# source data never leaves the workstation.
ANALYSIS = {
    "whisper_model": os.environ.get("FITA_WHISPER_MODEL", "tiny"),
    "cpu_threads": _setting("FITA_WHISPER_THREADS", 2, 1, 8),
    "transcription_timeout": _setting("FITA_TRANSCRIPTION_TIMEOUT", 3600, 60, 3600),
    "silence_db": -35,
    "silence_min_ms": 300,
    "scene_threshold": 0.32,
    "max_frames": 16,
}
if ANALYSIS["whisper_model"] not in ("tiny", "base", "small", "medium"):
    raise ValueError("FITA_WHISPER_MODEL must be a multilingual Whisper model: tiny, base, small or medium")

# M7 detector resources are independent from preview/export. Models are
# provisioned at build/setup; no model downloads occur during inference.
VISION_MODELS_DIR = Path(os.environ.get("FITA_VISION_MODELS_DIR", "/opt/fita/models"))
DETECTOR_TIMEOUT = _setting("FITA_DETECTOR_TIMEOUT", 3600, 30, 3600)
DETECTOR_MAX_EVENTS = 160
