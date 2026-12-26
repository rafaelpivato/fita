"""Read-only local speech evidence; no classifier, media decode or inferred emotions.

All timestamps are original-source Whisper estimates or already measured
acoustic silence intervals. Heuristics are editorial hints, not rankings.
"""
from collections import defaultdict
import math
import re
import unicodedata

MAX_WINDOW_MS = 120_000
MAX_ITEMS = 60
FILLERS = {
    "en": {"um", "uh", "erm", "hmm", "uhm"},
    # "um" is an ordinary Portuguese article/numeral and "é" a verb.
    "pt": {"ahn", "hã", "ã", "hum", "ah", "eh", "hmm"},
}
TOKEN = re.compile(r"[^\W_]+(?:['’][^\W_]+)*", re.UNICODE)


def tokens(text):
    return TOKEN.findall(unicodedata.normalize("NFC", text).casefold().replace("’", "'"))


def _valid_interval(item, duration):
    start, end = item.get("start_ms"), item.get("end_ms")
    return type(start) is int and type(end) is int and 0 <= start < end <= duration


def _overlaps(item, start, end):
    return item["start_ms"] < end and item["end_ms"] > start


def _units(transcript, duration, start, end):
    all_units = []
    segment_count = aligned_segments = 0
    for segment in transcript.get("segments", []):
        if not _valid_interval(segment, duration) or not _overlaps(segment, start, end):
            continue
        segment_count += 1
        aligned = []
        for word in segment.get("words", []):
            if (not _valid_interval(word, duration)
                    or not segment["start_ms"] <= word["start_ms"] < word["end_ms"] <= segment["end_ms"]
                    or not isinstance(word.get("text"), str) or not tokens(word["text"])):
                continue
            unit = {key: word[key] for key in ("text", "start_ms", "end_ms")}
            unit["timing"] = "word"
            probability = word.get("probability")
            if type(probability) in (float, int) and math.isfinite(probability) and 0 <= probability <= 1:
                unit["recognition_probability"] = probability
            aligned.append(unit)
        if aligned:
            aligned_segments += 1
            all_units.extend(word for word in aligned if _overlaps(word, start, end))
        elif isinstance(segment.get("text"), str) and tokens(segment["text"]):
            # No fabricated word timestamps. Include the whole original segment
            # even if it straddles a requested window boundary.
            all_units.append({key: segment[key] for key in ("text", "start_ms", "end_ms")}
                             | {"timing": "segment"})
    return sorted(all_units, key=lambda item: (item["start_ms"], item["end_ms"])), segment_count, aligned_segments


def _gap(left_end, right, silences):
    a, b = left_end, right["start_ms"]
    return {"start_ms": a, "end_ms": b, "duration_ms": b-a,
            "acoustic_silence_overlap_ms": sum(max(0, min(b, s["end_ms"])-max(a, s["start_ms"])) for s in silences)}


def _repetitions(runs):
    # Search exact 3–8-word phrases only inside contiguous word-aligned runs.
    # Never bridge missing alignment, long pauses or unrelated source clocks.
    matches = defaultdict(list)
    for run in runs:
        for start in range(len(run)):
            for size in range(3, min(8, len(run)-start)+1):
                words = [tokens(w["text"]) for w in run[start:start+size]]
                if any(len(w) != 1 for w in words):
                    break
                key = tuple(w[0] for w in words)
                phrase = run[start:start+size]
                matches[key].append((phrase[0]["start_ms"], max(w["end_ms"] for w in phrase)))
    groups = []
    for key, spans in sorted(matches.items(), key=lambda item: (-len(item[0]), item[0])):
        occurrences = []
        for a, b in sorted(set(spans)):
            if not occurrences or a >= occurrences[-1][1]:
                occurrences.append((a, b))
        if len(occurrences) < 2:
            continue
        # Suppress redundant subphrases already covered by a longer returned
        # phrase, while retaining partial restarts with additional occurrences.
        if any(all(any(x <= a and b <= y for x, y in larger) for a, b in occurrences)
               for _, larger in groups):
            continue
        groups.append((key, occurrences))
        if len(groups) >= 20:
            break
    return [{"normalized_text": " ".join(key), "word_count": len(key),
             "occurrence_count": len(spans), "occurrences": [
                {"start_ms": a, "end_ms": b} for a, b in spans[:MAX_ITEMS]],
             "occurrences_truncated": len(spans) > MAX_ITEMS} for key, spans in groups]


def inspect(analysis_id, start_ms=0, end_ms=None, take_gap_ms=800):
    from .analysis import successful, AnalysisError, language_selection
    row = successful(analysis_id)
    duration = row.source.duration_ms
    if (type(start_ms) is not int or not 0 <= start_ms < duration
            or type(take_gap_ms) is not int or not 400 <= take_gap_ms <= 3000):
        raise AnalysisError("Use a start within the source and take_gap_ms between 400 and 3000")
    end = min(duration, start_ms + MAX_WINDOW_MS) if end_ms is None else end_ms
    if type(end) is not int or not start_ms < end <= duration or end-start_ms > MAX_WINDOW_MS:
        raise AnalysisError("Select a valid source interval of at most 120 seconds")
    transcript = row.result.get("transcript", {})
    language = transcript.get("language")
    units, segment_count, aligned_segments = _units(transcript, duration, start_ms, end)
    silences = [s for s in row.result.get("silences", []) if _valid_interval(s, duration)
                and _overlaps(s, start_ms, end)]
    # Whisper gaps are not all acoustic silence and must not be called
    # hesitation with certainty. Mark separate candidate boundaries.
    takes = []
    pauses = []
    fillers = []
    runs = []
    current_run = []
    current = []
    current_end = 0
    filler_tokens = FILLERS.get(language, set())
    for unit in units:
        if current and unit["start_ms"]-current_end >= 300:
            pause = _gap(current_end, unit, silences)
            pause["timing"] = "word" if current[-1]["timing"] == unit["timing"] == "word" else "segment"
            pause["take_boundary_candidate"] = pause["duration_ms"] >= take_gap_ms
            pauses.append(pause)
            if pause["take_boundary_candidate"]:
                takes.append(current)
                current = []
                current_end = 0
        # Avoid matching across coarse segments or take boundaries.
        if unit["timing"] != "word" or (current_run and (not current or unit["start_ms"] - current_run[-1]["end_ms"] >= take_gap_ms)):
            if current_run:
                runs.append(current_run)
            current_run = []
        if unit["timing"] == "word":
            current_run.append(unit)
            words = tokens(unit["text"])
            if len(words) == 1 and words[0] in filler_tokens:
                fillers.append({"text": unit["text"], "start_ms": unit["start_ms"], "end_ms": unit["end_ms"]})
        current.append(unit)
        current_end = max(current_end, unit["end_ms"])
    if current:
        takes.append(current)
    if current_run:
        runs.append(current_run)

    def take(row_units):
        a = row_units[0]["start_ms"]
        b = max(x["end_ms"] for x in row_units)
        count = sum(len(tokens(x["text"])) for x in row_units)
        probs = [x["recognition_probability"] for x in row_units if "recognition_probability" in x]
        timing = {x["timing"] for x in row_units}
        return {"start_ms": a, "end_ms": b, "duration_ms": b-a,
                "recognized_text": " ".join(x["text"] for x in row_units),
                "word_count": count, "observed_words_per_minute": round(count * 60_000/(b-a), 1),
                "mean_recognition_probability": round(sum(probs)/len(probs), 3) if probs else None,
                "probability_word_count": len(probs),
                "timing": next(iter(timing)) if len(timing) == 1 else "mixed"}

    quality = row.result.get("audio_quality") or {}
    repeat_groups = _repetitions(runs)
    return {"analysis_id": str(row.pk), "source_id": str(row.source_id), "language": language,
            "language_requested": language_selection(row.profile)[0],
            "language_origin": language_selection(row.profile)[1],
            "transcript_status": transcript.get("status", "unavailable"),
            "window": {"start_ms": start_ms, "end_ms": end, "source_duration_ms": duration,
                       "next_start_ms": end if end < duration else None},
            "take_gap_ms": take_gap_ms,
            "word_timing": ("unavailable" if not aligned_segments else "estimated" if aligned_segments == segment_count else "partial"),
            "segment_count": segment_count, "aligned_segment_count": aligned_segments,
            "take_count": len(takes), "takes": [take(t) for t in takes[:MAX_ITEMS]],
            "pause_count": len(pauses), "pause_candidates": pauses[:MAX_ITEMS],
            "possible_filler_count": len(fillers), "possible_fillers": fillers[:MAX_ITEMS],
            "repeated_phrases": repeat_groups, "acoustic_silences": silences[:MAX_ITEMS],
            "source_audio_level": {k: quality.get(k) for k in ("state", "speech_rms_dbfs", "peak_dbfs", "noise_floor_dbfs")},
            "method": "transcript_delivery_heuristics_v1",
            "limitations": ["Take boundaries are gap-based candidates, not verified attempts or speaker identity.",
                "Exact repeated phrases only; paraphrases and stutters may be missed. Filler tokens may be meaningful speech.",
                "Word times and recognition probabilities are ASR estimates, not confidence, emotion or delivery-quality scores.",
                "Audio level values are source-wide, not per take. Review and select edits using the user's intent."],
            "truncated": any(len(x)>MAX_ITEMS for x in (takes, pauses, fillers, silences))}
