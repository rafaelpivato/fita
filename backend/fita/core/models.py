import uuid
from django.conf import settings
from django.db import models

class LoginThrottle(models.Model):
    # Rate limiting is shared by the web and MCP services. Credentials and
    # account state belong exclusively to Django's standard user model.
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, primary_key=True)
    failures = models.PositiveSmallIntegerField(default=0)
    locked_until = models.DateTimeField(null=True, blank=True)

class Job(models.Model):
    class State(models.TextChoices):
        QUEUED = "queued"
        RUNNING = "running"
        SUCCEEDED = "succeeded"
        FAILED = "failed"
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    state = models.CharField(max_length=16, choices=State.choices, default=State.QUEUED)
    kind = models.CharField(max_length=32, default="synthetic_smoke")
    attempts = models.PositiveSmallIntegerField(default=0)
    error = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

class Authorization(models.Model):
    # A browser-bound, short-lived authorization request. Only hashes are stored.
    id = models.CharField(primary_key=True, max_length=64)
    browser_hash = models.CharField(max_length=64)
    challenge = models.CharField(max_length=128)
    resource = models.CharField(max_length=512)
    state = models.CharField(max_length=1024, blank=True)
    expires_at = models.DateTimeField()

class Grant(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    auth_hash = models.CharField(max_length=64)
    code_hash = models.CharField(max_length=64, primary_key=True)
    challenge = models.CharField(max_length=128)
    resource = models.CharField(max_length=512)
    expires_at = models.DateTimeField()

class Token(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    auth_hash = models.CharField(max_length=64)
    digest = models.CharField(max_length=64, primary_key=True)
    resource = models.CharField(max_length=512)
    kind = models.CharField(max_length=8)
    family = models.UUIDField()
    expires_at = models.DateTimeField()
