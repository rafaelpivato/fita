import base64
import hashlib
import hmac
import re
import secrets
import uuid
from datetime import timedelta
from django.contrib.auth import authenticate, get_user_model
from django.db import transaction
from django.utils import timezone
from .models import LoginThrottle, Authorization, Grant, Token

CLIENT = "https://chatgpt.com/oauth/client.json"
REDIRECT = "https://chatgpt.com/connector_platform_oauth_redirect"
SCOPE = "fita"
PKCE = re.compile(r"^[A-Za-z0-9_-]{43}$")
VERIFIER = re.compile(r"^[A-Za-z0-9._~-]{43,128}$")

def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()

def initialized():
    return get_user_model().objects.exists()

def authenticate_user(username, password, request=None):
    """Throttle known accounts, then delegate credential checks to Django."""
    if (not isinstance(username, str) or not isinstance(password, str)
            or not 1 <= len(username) <= 150 or not 1 <= len(password) <= 256):
        return None
    user_model = get_user_model()
    username = user_model.normalize_username(username)
    with transaction.atomic():
        account = user_model.objects.filter(username=username).first()
        if account is None:
            # ModelBackend performs its dummy hash for unknown accounts.
            return authenticate(request, username=username, password=password)
        throttle, _ = LoginThrottle.objects.get_or_create(user=account)
        now = timezone.now()
        if throttle.locked_until and throttle.locked_until > now:
            return None
        user = authenticate(request, username=username, password=password)
        if user:
            throttle.failures = 0
            throttle.locked_until = None
        else:
            throttle.failures += 1
            if throttle.failures >= 5:
                throttle.failures = 0
                throttle.locked_until = now + timedelta(seconds=60)
        throttle.save(update_fields=["failures", "locked_until"])
        return user

def _active_credential(record):
    return (record.user.is_active and
            hmac.compare_digest(record.auth_hash, record.user.get_session_auth_hash()))

def begin(challenge, resource, state):
    now = timezone.now()
    browser = secrets.token_urlsafe(32)
    with transaction.atomic():
        Authorization.objects.filter(expires_at__lt=now).delete()
        Grant.objects.filter(expires_at__lt=now).delete()
        Token.objects.filter(expires_at__lt=now).delete()
        if Authorization.objects.count() >= 64:
            return None
        req = Authorization.objects.create(
            id=secrets.token_hex(32), browser_hash=digest(browser), challenge=challenge,
            resource=resource, state=state, expires_at=now+timedelta(minutes=10))
    return req.id, browser

def approve(identifier, browser, resource, user):
    if not isinstance(identifier, str) or not isinstance(browser, str) or not user.is_active:
        return None
    with transaction.atomic():
        row = Authorization.objects.filter(pk=identifier, resource=resource, expires_at__gt=timezone.now()).first()
        if not row or not hmac.compare_digest(row.browser_hash, digest(browser)):
            return None
        code = secrets.token_urlsafe(32)
        Grant.objects.create(code_hash=digest(code), challenge=row.challenge, resource=resource,
                             user=user, auth_hash=user.get_session_auth_hash(),
                             expires_at=timezone.now()+timedelta(minutes=2))
        state = row.state
        row.delete()
    return code, state

def _tokens(resource, user, auth_hash, family=None):
    family = family or uuid.uuid4()
    now = timezone.now()
    access, refresh = secrets.token_urlsafe(48), secrets.token_urlsafe(48)
    Token.objects.bulk_create([
        Token(digest=digest(access), resource=resource, family=family, kind="access",
              user=user, auth_hash=auth_hash,
              expires_at=now+timedelta(hours=1)),
        Token(digest=digest(refresh), resource=resource, family=family, kind="refresh",
              user=user, auth_hash=auth_hash,
              expires_at=now+timedelta(days=30)),
    ])
    return {"access_token":access, "refresh_token":refresh, "token_type":"Bearer",
            "expires_in":3600, "scope":SCOPE}

def exchange(code, verifier, resource):
    if not isinstance(code, str) or len(code) > 256 or not isinstance(verifier, str) or not VERIFIER.fullmatch(verifier):
        return None
    with transaction.atomic():
        row = Grant.objects.select_related("user").filter(pk=digest(code), resource=resource, expires_at__gt=timezone.now()).first()
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        if not row or not _active_credential(row) or not hmac.compare_digest(row.challenge, challenge):
            return None
        row.delete()
        return _tokens(resource, row.user, row.auth_hash)

def rotate(refresh, resource):
    if not isinstance(refresh, str) or len(refresh) > 256:
        return None
    with transaction.atomic():
        row = Token.objects.select_related("user").filter(pk=digest(refresh), kind="refresh", resource=resource,
                                   expires_at__gt=timezone.now()).first()
        if not row or not _active_credential(row):
            return None
        family = row.family
        Token.objects.filter(family=family).delete()
        return _tokens(resource, row.user, row.auth_hash, family)

def valid(token, resource):
    if not token or len(token) > 256:
        return False
    row = Token.objects.select_related("user").filter(
        pk=digest(token), resource=resource, kind="access", expires_at__gt=timezone.now()).first()
    return bool(row and _active_credential(row))
