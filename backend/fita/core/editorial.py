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
    if "speed_ramp" in segment:
        ramp = segment["speed_ramp"]
        if "speed" in segment or not isinstance(ramp, dict) or set(ramp) - {"start", "end", "steps"} or not {"start", "end"} <= set(ramp):
            raise MediaError("Speed ramp needs start/end rates and optional steps, not speed")
        start, end = ramp["start"], ramp["end"]
        steps = ramp.get("steps", 4)
        if (any(type(v) not in (int,float) or not .5 <= v <= 2 for v in (start,end))
                or type(steps) is not int or not 2 <= steps <= 8):
            raise MediaError("Speed ramp rates must be 0.5–2.0 and steps 2–8")
        if segment["end_ms"] - segment["start_ms"] < steps * 250:
            raise MediaError("Each speed ramp piece requires at least 250 source milliseconds")
        if any(segment.get(k) for k in ("fade_in_ms","fade_out_ms","audio_fade_in_ms","audio_fade_out_ms")) or any(k in segment for k in ("zoom_start","zoom_end")):
            raise MediaError("Use fades and animated zoom on separate clips from a speed ramp")
        result["speed_ramp"] = {"start":float(start),"end":float(end),"steps":steps}
    if "freeze_ms" in segment:
        hold = segment["freeze_ms"]
        if type(hold) is not int or not 0 <= hold <= 10000:
            raise MediaError("Freeze must be 0–10000 output milliseconds")
        result["freeze_ms"] = hold
    return result


def ramp_pieces(segment):
    """Bounded staircase approximation of a source-time linear speed ramp.

    The immutable source segment is not changed; only the captured rendition
    expands to ordered subclips, each with a pitch-preserving constant tempo.
    """
    ramp = segment.get("speed_ramp")
    if not ramp:
        return [segment]
    a, b, steps = segment["start_ms"], segment["end_ms"], ramp["steps"]
    pieces = []
    for i in range(steps):
        start = a + (b-a)*i//steps
        end = a + (b-a)*(i+1)//steps
        rate = round(ramp["start"]+(ramp["end"]-ramp["start"])*i/(steps-1), 6)
        piece = {k:v for k,v in segment.items() if k not in {"speed_ramp","freeze_ms","captions"}}
        piece.update(start_ms=start,end_ms=end,speed=rate)
        if i == steps-1 and "freeze_ms" in segment:
            piece["freeze_ms"] = segment["freeze_ms"]
        if "captions" in segment:
            piece["captions"] = [{**c,"start_ms":max(start,c["start_ms"]),"end_ms":min(end,c["end_ms"])}
                                 for c in segment["captions"] if max(start,c["start_ms"]) < min(end,c["end_ms"])]
            for c in piece["captions"]:
                if "word_timings" in c:
                    c["word_timings"]=[{**w,"start_ms":max(start,w["start_ms"]),"end_ms":min(end,w["end_ms"])}
                                       for w in c["word_timings"] if max(start,w["start_ms"])<min(end,w["end_ms"])]
        pieces.append(piece)
    return pieces


def source_offset_ms(segment, milliseconds):
    """Exact source-relative to moving-output-relative time map (excludes hold)."""
    if "speed_ramp" in segment:
        end = segment["start_ms"]+milliseconds
        return sum((source_offset_ms(p,max(0,min(p["end_ms"],end)-p["start_ms"]))
                    for p in ramp_pieces(segment)), Fraction(0))
    return Fraction(milliseconds) / Fraction(str(segment.get("speed", 1)))


def moving_ms(segment):
    return source_offset_ms(segment, segment["end_ms"] - segment["start_ms"])


def segment_duration_ms(segment):
    # Preserve the integral recipe clock, rounding a transformed clip once,
    # then quantize cumulative edit boundaries to the rendition frame clock.
    if "speed_ramp" in segment:
        return sum(segment_duration_ms(p) for p in ramp_pieces(segment))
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
    audio_fades = {}
    for k in ("audio_fade_in_ms","audio_fade_out_ms"):
        if k in segment:
            v = segment[k]
            if type(v) is not int or not 0 <= v <= duration:
                raise MediaError("Independent audio fades must fit the segment")
            audio_fades[k]=v
    if (audio_fades.get("audio_fade_in_ms",fades.get("fade_in_ms",0))
            +audio_fades.get("audio_fade_out_ms",fades.get("fade_out_ms",0)))>duration:
        raise MediaError("Independent audio fades may not overlap")
    result.update(audio_fades)
    if "transition_out" in segment:
        transition=segment["transition_out"]
        if (not isinstance(transition,dict) or set(transition)!={"type","duration_ms"}
                or transition["type"] not in ("dissolve","slide_left","slide_right")
                or type(transition["duration_ms"]) is not int or not 100<=transition["duration_ms"]<=2000):
            raise MediaError("Transition requires dissolve/slide_left/slide_right and 100–2000 output ms")
        result["transition_out"]=transition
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
        normalized = []
        from . import visual
        for caption in captions:
            if not isinstance(caption, dict) or not {"start_ms", "end_ms", "text"} <= set(caption) or set(caption)-{"start_ms","end_ms","text","style","emphasis","word_timings"}:
                raise MediaError("Caption requires start_ms, end_ms and text")
            a, b, text = caption["start_ms"], caption["end_ms"], caption["text"]
            if type(a) is not int or type(b) is not int or not previous <= a < b <= end:
                raise MediaError("Captions must be ordered, non-overlapping and within the segment")
            item = {"start_ms":a,"end_ms":b,"text":visual.plain_text(text)}
            if "style" in caption:
                item["style"] = visual.style(caption["style"])
            if "emphasis" in caption:
                item["emphasis"] = visual.emphasis(caption["emphasis"],text)
            if "word_timings" in caption:
                item["word_timings"]=visual.word_timings(caption["word_timings"],text,a,b)
            normalized.append(item)
            previous = b
        result["captions"] = normalized
    return result


def frames(ms, fps):
    return (ms * fps + 999) // 1000


def nearest_frame(ms, fps):
    """Quantize absolute timeline time to the nearest frame, ties rounded up."""
    return (ms * fps + 500) // 1000


def transition_overlap(segments):
    """Validate bounded overlaps; a middle clip must have solo playback."""
    from .media import MediaError
    total=0
    incoming=0
    for i,segment in enumerate(segments):
        outgoing=segment.get("transition_out",{}).get("duration_ms",0)
        if outgoing and i==len(segments)-1:
            raise MediaError("Final segment may not have an outgoing transition")
        if "speed_ramp" in segment and (incoming or outgoing):
            raise MediaError("Transitions involving a speed ramp are not yet supported")
        if incoming+outgoing>=segment_duration_ms(segment):
            raise MediaError("Transitions must leave non-overlapping playback within each clip")
        total+=outgoing
        incoming=outgoing
    return total


def expand_ramps(segments):
    expanded=[]
    for index,segment in enumerate(segments):
        for piece_index,piece in enumerate(ramp_pieces(segment)):
            expanded.append({**piece,"recipe_segment_index":index,"ramp_piece_index":piece_index,
                             "recipe_source_offset_ms":piece["start_ms"]-segment["start_ms"]})
    return expanded


def transition_plan(segments,fps):
    """Quantize overlapping absolute boundaries with no accumulated drift."""
    from .media import MediaError
    transition_overlap(segments)
    if any("speed_ramp" in s for s in segments):
        segments=expand_ramps(segments)
    timeline=[]
    elapsed=0
    previous_end=0
    for i,segment in enumerate(segments):
        start=nearest_frame(elapsed,fps)
        end=nearest_frame(elapsed+segment_duration_ms(segment),fps)
        incoming=previous_end-start
        planned={**segment,"output_start_frame":start,"output_end_frame":end}
        if i and segments[i-1].get("transition_out"):
            if incoming<1:
                raise MediaError("Transition is shorter than a frame at this rendition FPS")
            planned["transition_in_frames"]=incoming
        count=end-start
        if "speed" in segment or "freeze_ms" in segment:
            planned["source_playback_frames"]=max(1,min(count,nearest_frame(moving_ms(segment),fps))) if segment.get("freeze_ms") else count
        timeline.append(planned)
        previous_end=end
        elapsed+=segment_duration_ms(segment)-segment.get("transition_out",{}).get("duration_ms",0)
    captions=[]
    for i,segment in enumerate(timeline):
        a,b=segment["output_start_frame"],segment["output_end_frame"]
        incoming=segment.get("transition_in_frames",0)
        outgoing=timeline[i+1].get("transition_in_frames",0) if i+1<len(timeline) else 0
        if b-a<=incoming+outgoing:
            raise MediaError("Transition needs at least one solo frame at this rendition FPS")
        lower,upper=a+incoming//2,b-outgoing+outgoing//2
        moving=segment.get("source_playback_frames",b-a)
        for caption in segment.get("captions",[]):
            start=max(lower,a+math.ceil(source_offset_ms(segment,caption["start_ms"]-segment["start_ms"])*fps/1000))
            end=min(upper,a+moving,a+math.ceil(source_offset_ms(segment,caption["end_ms"]-segment["start_ms"])*fps/1000))
            if start<end:
                from .visual import timed_events
                captions.extend(timed_events({**caption,"source_id":segment["source_id"],"output_start_frame":start,"output_end_frame":end},
                                lambda ms:a+math.ceil(source_offset_ms(segment,ms-segment["start_ms"])*fps/1000)))
    return {"timeline":timeline,"output_frames":previous_end,"caption_timeline":captions,
            "timeline_quantization":"cumulative_overlap_v4"}


def plan(segments, fps):
    if any("transition_out" in segment for segment in segments):
        return transition_plan(segments,fps)
    # Quantize cumulative cut positions, not each source duration. Rounding
    # every clip up independently introduces an accumulating delay against
    # the continuous audio clock. Reserve a frame per remaining segment so
    # even an export at a lower FPS cannot silently drop a clip.
    ramped = any("speed_ramp" in s for s in segments)
    if ramped:
        segments = expand_ramps(segments)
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
                from .visual import timed_events
                captions.extend(timed_events({**caption,"source_id":segment["source_id"],"output_start_frame":a,"output_end_frame":b},
                                lambda ms:cursor+math.ceil(source_offset_ms(segment,ms-segment["start_ms"])*fps/1000)))
        cursor += count
    return {"timeline": timeline, "output_frames": cursor, "caption_timeline": captions,
            "timeline_quantization": "cumulative_ramp_v3" if ramped else ("cumulative_retime_v2" if retimed else "cumulative_nearest_v1")}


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
    """Render validated text with generated ASS styles and numeric overrides."""
    from . import visual
    w,h,fps=(profile[k] for k in ("width","height","fps"))
    header=f"""[Script Info]
ScriptType: v4.00+
PlayResX: {w}
PlayResY: {h}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
"""
    events=profile["caption_timeline"]
    base=profile.get("video",{}).get("caption_style",{})
    styles=[]
    dialogues=[]
    def timestamp(frame):
        cs=frame*100//fps
        return f"{cs//360000}:{cs//6000%60:02}:{cs//100%60:02}.{cs%100:02}"
    for index,c in enumerate(events):
        effective={**base,**({"position":"top"} if c.get("overlay") else {}),**c.get("style",{})}
        position={"bottom":2,"center":5,"top":8}[effective.get("position","bottom")]
        size=max(10,round(min(w,h)*effective.get("size_pct",6.5)/100))
        primary=visual.ass_color(effective.get("color","#FFFFFF"))
        outline=visual.ass_color(effective.get("outline_color","#000000"))
        bold=-1 if effective.get("bold",True) else 0
        styles.append(f"Style: Caption{index},DejaVu Sans,{size},{primary},{primary},{outline},&H00000000,{bold},0,0,0,100,100,0,0,1,{effective.get('outline_width',1.5)},0,{position},{max(4,w//20)},{max(4,w//20)},{max(5,h//12)},1")
        layer=1 if c.get("overlay") else 0
        dialogues.append(f'Dialogue: {layer},{timestamp(c["output_start_frame"])},{timestamp(c["output_end_frame"])},Caption{index},,0,0,0,,{visual.event_text(c,effective,fps)}')
    return header+"\n".join(styles)+"\n\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"+"\n".join(dialogues)+"\n"
