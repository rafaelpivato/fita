"""Pure, bounded source-time recipe validation and frame-time planning."""
import math
from fractions import Fraction

from django.conf import settings


def validate_retime(segment):
    """Bound constant-rate transforms in source time and tail holds in output time."""
    from .media import MediaError

    result = {}
    if "speed" in segment:
        speed = segment["speed"]
        if type(speed) not in (int, float) or not .5 <= speed <= 2:
            raise MediaError("Speed must be between 0.5 and 2.0")
        result["speed"] = float(speed)
    if "freeze_ms" in segment:
        hold = segment["freeze_ms"]
        if type(hold) is not int or not 0 <= hold <= 10000:
            raise MediaError("Freeze must be 0–10000 output milliseconds")
        result["freeze_ms"] = hold
    return result


def source_offset_ms(segment, milliseconds):
    """Exact source-relative to moving-output-relative time map (excludes hold)."""
    return Fraction(milliseconds) / Fraction(str(segment.get("speed", 1)))


def moving_ms(segment):
    return source_offset_ms(segment, segment["end_ms"] - segment["start_ms"])


def segment_duration_ms(segment):
    # Preserve the integral recipe clock, rounding a transformed clip once,
    # then quantize cumulative edit boundaries to the rendition frame clock.
    return int(moving_ms(segment) + Fraction(1, 2)) + segment.get("freeze_ms", 0)


def validate_effects(segment, source):
    from .media import MediaError, _get
    from .models import AssetAnalysis, Job

    begin, end = segment["start_ms"], segment["end_ms"]
    result = validate_retime(segment)
    duration = segment_duration_ms({**segment, **result})
    fades = {}
    for key in ("fade_in_ms", "fade_out_ms"):
        if key in segment:
            value = segment[key]
            if type(value) is not int or not 0 <= value <= duration:
                raise MediaError("Fades must be nonnegative integer milliseconds within the segment")
            fades[key] = value
    if sum(fades.values()) > duration:
        raise MediaError("Fades may not overlap")
    result.update(fades)
    for key in ("zoom_start", "zoom_end"):
        if key in segment:
            value = segment[key]
            if type(value) not in (int, float) or not 1 <= value <= 2:
                raise MediaError("Centered zoom must be between 1 and 2")
            result[key] = float(value)
    if "source_gain_db" in segment:
        from .music import validate_gain
        result["source_gain_db"] = validate_gain(segment["source_gain_db"])
    if "audio_treatment" in segment:
        from .audio_processing import validate_treatment
        result["audio_treatment"] = validate_treatment(segment["audio_treatment"], partial=True)
    if "analysis_id" in segment:
        row = _get(AssetAnalysis, segment["analysis_id"])
        if row.source_id != source.id or not Job.objects.filter(analysis=row, state=Job.State.SUCCEEDED).exists():
            raise MediaError("Analysis must be completed and belong to this source")
        result["analysis_id"] = str(row.id)
    if "captions" in segment:
        captions = segment["captions"]
        if not isinstance(captions, list) or len(captions) > 100:
            raise MediaError("Provide up to 100 captions per segment")
        previous = begin
        for caption in captions:
            if not isinstance(caption, dict) or set(caption) != {"start_ms", "end_ms", "text"}:
                raise MediaError("Caption requires start_ms, end_ms and text")
            a, b, text = caption["start_ms"], caption["end_ms"], caption["text"]
            if type(a) is not int or type(b) is not int or not previous <= a < b <= end:
                raise MediaError("Captions must be ordered, non-overlapping and within the segment")
            if not isinstance(text, str) or not 1 <= len(text.strip()) <= 300 or any(ord(c) < 32 or c in "{}\\" for c in text):
                raise MediaError("Caption requires plain text, 1–300 characters, without control or ASS markup")
            previous = b
        result["captions"] = captions
    return result


def frames(ms, fps):
    return (ms * fps + 999) // 1000


def nearest_frame(ms, fps):
    """Quantize absolute timeline time to the nearest frame, ties rounded up."""
    return (ms * fps + 500) // 1000


def plan(segments, fps):
    # Quantize cumulative cut positions, not each source duration. Rounding
    # every clip up independently introduces an accumulating delay against
    # the continuous audio clock. Reserve a frame per remaining segment so
    # even an export at a lower FPS cannot silently drop a clip.
    durations = [segment_duration_ms(segment) for segment in segments]
    retimed = any("speed" in segment or "freeze_ms" in segment for segment in segments)
    total_frames = max(len(segments), nearest_frame(sum(durations), fps))
    cursor = 0
    elapsed = 0
    timeline, captions = [], []
    for index, (segment, duration) in enumerate(zip(segments, durations)):
        elapsed += duration
        remaining = len(segments) - index - 1
        end_frame = max(cursor + 1, min(nearest_frame(elapsed, fps), total_frames - remaining))
        count = end_frame - cursor
        planned = {**segment, "output_start_frame": cursor, "output_end_frame": end_frame}
        moving_frames = count
        if "speed" in segment or "freeze_ms" in segment:
            if segment.get("freeze_ms"):
                moving_frames = max(1, min(count, nearest_frame(moving_ms(segment), fps)))
            planned["source_playback_frames"] = moving_frames
        timeline.append(planned)
        for caption in segment.get("captions", []):
            a = cursor + math.ceil(source_offset_ms(segment, caption["start_ms"] - segment["start_ms"]) * fps / 1000)
            b = min(cursor + moving_frames, cursor + math.ceil(source_offset_ms(segment, caption["end_ms"] - segment["start_ms"]) * fps / 1000))
            if a < b:
                captions.append({**caption, "source_id": segment["source_id"],
                                 "output_start_frame": a, "output_end_frame": b})
        cursor += count
    return {"timeline": timeline, "output_frames": cursor, "caption_timeline": captions,
            "timeline_quantization": "cumulative_retime_v2" if retimed else "cumulative_nearest_v1"}


def suggest(project_id, source_ids, remove_silence=True, include_captions=True,
            min_silence_ms=500, keep_silence_ms=150):
    """Read-only proposal using completed analysis; keep source order and never mutate originals."""
    from .media import MediaError, _get, validate_segments
    from .models import Project, SourceAsset, Job

    project = _get(Project, project_id)
    if not isinstance(source_ids, list) or not 1 <= len(source_ids) <= settings.MAX_SEGMENTS:
        raise MediaError("Provide an ordered list of source IDs")
    if type(remove_silence) is not bool or type(include_captions) is not bool:
        raise MediaError("Options must be boolean")
    if type(min_silence_ms) is not int or type(keep_silence_ms) is not int or not 100 <= min_silence_ms <= 10000 or not 0 <= keep_silence_ms <= 1000:
        raise MediaError("Invalid silence threshold or padding")
    segments = []
    from .configuration import processing
    minimum = math.ceil(1000 / processing()["preview_fps"])
    for identifier in source_ids:
        source = _get(SourceAsset, identifier)
        if source.project_id != project.id:
            raise MediaError("All sources must belong to the project")
        analysis = source.analyses.filter(job__state=Job.State.SUCCEEDED).order_by("-number").first()
        if not analysis:
            raise MediaError("Complete source analysis before proposing an edit")
        result = analysis.result
        cursor = 0
        intervals = []
        if remove_silence:
            for silence in sorted(result.get("silences", []), key=lambda s: s["start_ms"]):
                a, b = silence["start_ms"], silence["end_ms"]
                if b - a < min_silence_ms:
                    continue
                a = min(b, a + keep_silence_ms) if a > 0 else 0
                b = max(a, b - keep_silence_ms) if b < source.duration_ms - 40 else source.duration_ms
                if b - a < minimum:
                    continue
                if a - cursor >= minimum:
                    intervals.append((cursor, a))
                cursor = max(cursor, b)
        if source.duration_ms - cursor >= minimum:
            intervals.append((cursor, source.duration_ms))
        for a, b in intervals:
            segment = {"source_id": str(source.id), "analysis_id": str(analysis.id), "start_ms": a, "end_ms": b}
            if include_captions:
                captions, previous = [], a
                for line in result.get("transcript", {}).get("segments", []):
                    start, end = max(previous, line["start_ms"]), min(b, line["end_ms"])
                    text = " ".join(line["text"].split()).translate(str.maketrans({"\\": "＼", "{": "｛", "}": "｝"}))
                    if start < end and text:
                        if len(text) > 300:
                            raise MediaError("Transcript caption exceeds 300 characters; split it manually")
                        captions.append({"start_ms": start, "end_ms": end, "text": text})
                        previous = end
                segment["captions"] = captions
            segments.append(segment)
    if not segments:
        raise MediaError("No segments remain; disable silence removal or select another source")
    normalized, duration = validate_segments(project.id, segments)
    return {"project_id": str(project.id), "segments": normalized, "duration_ms": duration,
            "proposal_only": True, "source_duration_ms": sum(_get(SourceAsset, i).duration_ms for i in source_ids)}


def ass_text(profile):
    """Static style; all event text is validated plain text, never interpreted as a filter."""
    w, h, fps = (profile[k] for k in ("width", "height", "fps"))
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {w}
PlayResY: {h}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Caption,DejaVu Sans,{max(10, round(min(w,h)*.065))},&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,-1,0,0,0,100,100,0,0,1,1.5,0,2,{max(4,w//20)},{max(4,w//20)},{max(5,h//12)},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    def timestamp(frame):
        cs = frame * 100 // fps
        return f"{cs//360000}:{cs//6000%60:02}:{cs//100%60:02}.{cs%100:02}"
    for c in profile["caption_timeline"]:
        header += f'Dialogue: 0,{timestamp(c["output_start_frame"])},{timestamp(c["output_end_frame"])},Caption,,0,0,0,,{c["text"]}\n'
    return header
