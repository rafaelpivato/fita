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
        CANCELLED = "cancelled"
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    state = models.CharField(max_length=16, choices=State.choices, default=State.QUEUED)
    kind = models.CharField(max_length=32, default="synthetic_smoke")
    rendition = models.OneToOneField("Rendition", on_delete=models.PROTECT, null=True, blank=True, related_name="job")
    analysis = models.OneToOneField("AssetAnalysis", on_delete=models.PROTECT, null=True, blank=True, related_name="job")
    music_analysis = models.OneToOneField("MusicAnalysis", on_delete=models.PROTECT, null=True, blank=True, related_name="job")
    attempts = models.PositiveSmallIntegerField(default=0)
    progress = models.PositiveSmallIntegerField(default=0)
    stage = models.CharField(max_length=48, default="queued")
    cancel_requested = models.BooleanField(default=False)
    run_token = models.CharField(max_length=36, blank=True)
    heartbeat_at = models.DateTimeField(null=True, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    artifacts_purged_at = models.DateTimeField(null=True, blank=True)
    # Synthetic jobs also capture the processing profile at queue time.
    profile = models.JSONField(default=dict, blank=True)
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

class Collection(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=120)
    created_at = models.DateTimeField(auto_now_add=True)


class Project(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    collection = models.ForeignKey(Collection, on_delete=models.PROTECT, related_name="projects")
    name = models.CharField(max_length=120)
    transcription_language = models.CharField(
        max_length=4, default="auto", choices=[("auto", "Automatic"), ("pt", "Portuguese (Brazil)"), ("en", "English")])
    created_at = models.DateTimeField(auto_now_add=True)


class SourceAsset(models.Model):
    """Original bytes are immutable; storage paths are generated from the asset ID."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    project = models.ForeignKey(Project, on_delete=models.PROTECT, related_name="sources")
    original_asset = models.ForeignKey("self", on_delete=models.PROTECT, null=True, blank=True, related_name="reuses")
    name = models.CharField(max_length=255)
    size_bytes = models.PositiveBigIntegerField()
    sha256 = models.CharField(max_length=64)
    mime_type = models.CharField(max_length=64)
    duration_ms = models.PositiveBigIntegerField()
    width = models.PositiveIntegerField()
    height = models.PositiveIntegerField()
    has_audio = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)


class Composition(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    project = models.ForeignKey(Project, on_delete=models.PROTECT, related_name="compositions")
    name = models.CharField(max_length=120)
    created_at = models.DateTimeField(auto_now_add=True)


class EditVersion(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    composition = models.ForeignKey(Composition, on_delete=models.PROTECT, related_name="versions")
    number = models.PositiveIntegerField()
    # Ordered, validated integer-millisecond intervals. No in-place edits.
    segments = models.JSONField()
    audio = models.JSONField(default=dict, blank=True)
    audio_processing = models.JSONField(default=dict, blank=True)
    video = models.JSONField(default=dict, blank=True)
    duration_ms = models.PositiveBigIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["composition", "number"], name="unique_edit_version")]


class Rendition(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    edit = models.ForeignKey(EditVersion, on_delete=models.PROTECT, related_name="renditions")
    profile = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)


class AssetAnalysis(models.Model):
    """Immutable result for a source and processing profile; jobs own execution state."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    source = models.ForeignKey(SourceAsset, on_delete=models.PROTECT, related_name="analyses")
    number = models.PositiveIntegerField()
    profile = models.JSONField()
    result = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["source", "number"], name="unique_asset_analysis")]


class MusicAsset(models.Model):
    """An immutable audio-only original explicitly authorized by the owner."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=255)
    size_bytes = models.PositiveBigIntegerField()
    sha256 = models.CharField(max_length=64)
    mime_type = models.CharField(max_length=64)
    duration_ms = models.PositiveBigIntegerField()
    catalog_key = models.CharField(max_length=80, unique=True, null=True, blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)


class WorkspaceSettings(models.Model):
    """Singleton overrides persisted across runtime restarts."""
    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    processing = models.JSONField(default=dict)
    updated_at = models.DateTimeField(auto_now=True)


class MusicAnalysis(models.Model):
    """Versioned local onset and beat estimates for authorized originals."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    music = models.ForeignKey(MusicAsset, on_delete=models.PROTECT, related_name="analyses")
    number = models.PositiveIntegerField()
    profile = models.JSONField()
    result = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["music", "number"], name="unique_music_analysis")]


class PendingMediaCleanup(models.Model):
    """Durable directory deletion intent, created with the metadata deletion."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    kind = models.CharField(max_length=8, choices=[("sources", "Sources"), ("music", "Music"), ("jobs", "Jobs")])
    target_id = models.UUIDField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["kind", "target_id"], name="unique_pending_media_cleanup")]
