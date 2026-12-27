"""Bundled, immutable, offline starter catalog; no remote acquisition."""
import json
import re
from pathlib import Path
from urllib.parse import urlsplit

from django.core.files import File

from .models import MusicAsset

ROOT = Path(__file__).resolve().parent / "music_catalog"
MOODS = ("rhythmic", "upbeat", "calm", "suspenseful", "neutral", "urban", "party", "energetic", "playful", "lifestyle")
FIELDS = {"creator", "permissions", "source_url", "attribution", "permitted_uses", "mood", "genre", "energy", "bpm", "tags"}


def matches(item, query="", mood=""):
    meta = item.get("metadata", {})
    if mood and meta.get("mood", "").casefold() != mood.casefold():
        return False
    return all(word in " ".join([str(item.get("name", "")), json.dumps(meta, ensure_ascii=False)]).casefold()
               for word in query.casefold().split())


def owner_metadata(value):
    from .media import MediaError
    if not isinstance(value, dict) or set(value) - FIELDS:
        raise MediaError("Invalid audio metadata")
    result = {"origin": "owner_upload"}
    for key, item in value.items():
        if key == "bpm":
            if type(item) is not int or not 20 <= item <= 300:
                raise MediaError("BPM must be between 20 and 300")
        elif key == "energy":
            if type(item) is not int or not 1 <= item <= 5:
                raise MediaError("Energy must be between 1 and 5")
        elif key == "tags":
            if not isinstance(item, list) or len(item) > 12 or any(
                not isinstance(tag, str) or not 0 < len(tag.strip()) <= 40 for tag in item
            ):
                raise MediaError("Tags must be a list of up to 12 short labels")
            item = [tag.strip() for tag in item]
        else:
            if not isinstance(item, str) or len(item) > (1000 if key in ("permissions", "permitted_uses") else 500):
                raise MediaError("Invalid audio metadata text")
            item = item.strip()
            if key == "source_url" and item:
                try:
                    url = urlsplit(item)
                    if url.scheme not in ("http", "https") or not url.hostname or url.username is not None:
                        raise ValueError
                except ValueError:
                    raise MediaError("Source URL must be an HTTP(S) reference") from None
            if key == "genre" and len(item) > 80:
                raise MediaError("Genre must be at most 80 characters")
            if key == "mood" and item and item not in MOODS:
                raise MediaError("Unknown music mood")
        if item not in ("", []):
            result[key] = item
    result.setdefault("permissions", "Owner confirmed permission on upload; further details not recorded.")
    return result


def _entries():
    return json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))


def _public(entry, imported):
    return {key: value for key, value in entry.items() if key != "filename"} | {
        "music_id": imported.get(entry["id"])
    }


def listing(query="", mood=""):
    from .media import MediaError
    if not isinstance(query, str) or len(query) > 200 or not isinstance(mood, str) or len(mood) > 80:
        raise MediaError("Invalid search filter")
    imported = {key: str(identifier) for key, identifier in MusicAsset.objects.exclude(catalog_key=None)
                .values_list("catalog_key", "id")}
    return [_public(entry, imported) for entry in _entries() if matches(entry, query, mood)]


def find(identifier):
    from .media import MediaError
    if not isinstance(identifier, str) or not re.fullmatch(r"[a-z0-9-]{1,80}", identifier):
        raise MediaError("Unknown catalog track")
    for entry in _entries():
        if entry["id"] == identifier:
            return entry
    raise MediaError("Unknown catalog track")


def file_for(entry):
    filename = entry["filename"]
    if Path(filename).name != filename or not filename.endswith(".mp3"):
        raise ValueError("Invalid bundled audio filename")
    return ROOT / filename


def import_track(identifier, authorized):
    from . import music
    from .media import MediaError
    if authorized is not True:
        raise MediaError("Confirm permission to use this catalog track")
    entry = find(identifier)
    try:
        with file_for(entry).open("rb") as source:
            return music.import_audio(File(source, name=entry["name"] + ".mp3"), True,
                                      entry["metadata"], entry["id"], entry["sha256"])
    except OSError:
        raise MediaError("Bundled catalog audio is unavailable") from None
