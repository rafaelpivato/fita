import uuid
from django.db import models

class Owner(models.Model):
    # Singleton. There is deliberately no user table or registration flow.
    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    password_hash = models.CharField(max_length=256)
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
    code_hash = models.CharField(max_length=64, primary_key=True)
    challenge = models.CharField(max_length=128)
    resource = models.CharField(max_length=512)
    expires_at = models.DateTimeField()

class Token(models.Model):
    digest = models.CharField(max_length=64, primary_key=True)
    resource = models.CharField(max_length=512)
    kind = models.CharField(max_length=8)
    family = models.UUIDField()
    expires_at = models.DateTimeField()
