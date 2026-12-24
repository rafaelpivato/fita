import base64
import hashlib
import hmac
import re
import secrets
import uuid
from datetime import timedelta
from django.contrib.auth.hashers import check_password, make_password
from django.db import transaction, IntegrityError
from django.utils import timezone
from .models import Owner, Authorization, Grant, Token

CLIENT = "https://chatgpt.com/oauth/client.json"
REDIRECT = "https://chatgpt.com/connector_platform_oauth_redirect"
SCOPE = "fita"
PKCE = re.compile(r"^[A-Za-z0-9_-]{43}$")
VERIFIER = re.compile(r"^[A-Za-z0-9._~-]{43,128}$")

def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()

def initialized():
    return Owner.objects.filter(pk=1).exists()

def setup(password):
    if not isinstance(password, str) or not 12 <= len(password) <= 256:
        return False
    try:
        Owner.objects.create(pk=1, password_hash=make_password(password))
    except IntegrityError:
        return False
    return True

def authenticate(password):
    if not isinstance(password, str) or len(password) > 256:
        return False
    with transaction.atomic():
        owner = Owner.objects.filter(pk=1).first()
        if not owner:
            return False
        now = timezone.now()
        if owner.locked_until and owner.locked_until > now:
            return False
        good = check_password(password, owner.password_hash)
        if good:
            owner.failures = 0
            owner.locked_until = None
        else:
            owner.failures += 1
            if owner.failures >= 5:
                owner.failures = 0
                owner.locked_until = now + timedelta(seconds=60)
        owner.save(update_fields=["failures", "locked_until"])
        return good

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

def approve(identifier, browser, resource):
    if not isinstance(identifier, str) or not isinstance(browser, str):
        return None
    with transaction.atomic():
        row = Authorization.objects.filter(pk=identifier, resource=resource, expires_at__gt=timezone.now()).first()
        if not row or not hmac.compare_digest(row.browser_hash, digest(browser)):
            return None
        code = secrets.token_urlsafe(32)
        Grant.objects.create(code_hash=digest(code), challenge=row.challenge, resource=resource,
                             expires_at=timezone.now()+timedelta(minutes=2))
        state = row.state
        row.delete()
    return code, state

def _tokens(resource, family=None):
    family = family or uuid.uuid4()
    now = timezone.now()
    access, refresh = secrets.token_urlsafe(48), secrets.token_urlsafe(48)
    Token.objects.bulk_create([
        Token(digest=digest(access), resource=resource, family=family, kind="access",
              expires_at=now+timedelta(hours=1)),
        Token(digest=digest(refresh), resource=resource, family=family, kind="refresh",
              expires_at=now+timedelta(days=30)),
    ])
    return {"access_token":access, "refresh_token":refresh, "token_type":"Bearer",
            "expires_in":3600, "scope":SCOPE}

def exchange(code, verifier, resource):
    if not isinstance(code, str) or len(code) > 256 or not isinstance(verifier, str) or not VERIFIER.fullmatch(verifier):
        return None
    with transaction.atomic():
        row = Grant.objects.filter(pk=digest(code), resource=resource, expires_at__gt=timezone.now()).first()
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        if not row or not hmac.compare_digest(row.challenge, challenge):
            return None
        row.delete()
        return _tokens(resource)

def rotate(refresh, resource):
    if not isinstance(refresh, str) or len(refresh) > 256:
        return None
    with transaction.atomic():
        row = Token.objects.filter(pk=digest(refresh), kind="refresh", resource=resource,
                                   expires_at__gt=timezone.now()).first()
        if not row:
            return None
        family = row.family
        Token.objects.filter(family=family).delete()
        return _tokens(resource, family)

def valid(token, resource):
    return bool(token and len(token) <= 256 and Token.objects.filter(
        pk=digest(token), resource=resource, kind="access", expires_at__gt=timezone.now()).exists())
