"""Local storage accounting. No original or model cache deletion."""
import os
import shutil
from django.conf import settings
from django.db.models import Sum
from .models import Job, MusicAsset, PendingMediaCleanup, SourceAsset


def _bytes(root):
    total = 0
    if not root.is_dir() or root.is_symlink():
        return total
    for base, directories, files in os.walk(root,followlinks=False):
        directories[:] = [d for d in directories if not (root.__class__(base)/d).is_symlink()]
        for name in files:
            path = root.__class__(base)/name
            try:
                if not path.is_symlink() and path.is_file():
                    total += path.stat().st_size
            except FileNotFoundError:
                continue
    return total


def report():
    root = settings.DATA_DIR
    disk = shutil.disk_usage(root)
    originals = SourceAsset.objects.filter(original_asset__isnull=True)
    return {"source_originals": originals.count(), "source_references": SourceAsset.objects.exclude(original_asset=None).count(),
            "source_bytes": originals.aggregate(n=Sum("size_bytes"))["n"] or 0,
            "music_count": MusicAsset.objects.count(), "music_bytes": MusicAsset.objects.aggregate(n=Sum("size_bytes"))["n"] or 0,
            "artifact_bytes": _bytes(root/"jobs"), "model_cache_bytes": _bytes(root/"models"),
            "disk_total_bytes": disk.total, "disk_free_bytes": disk.free,
            "pending_cleanup_count": PendingMediaCleanup.objects.count(),
            "purgeable_jobs": Job.objects.filter(state__in=("succeeded","failed","cancelled"),artifacts_purged_at__isnull=True)
                .exclude(kind="source_analysis",state="succeeded").count()}
