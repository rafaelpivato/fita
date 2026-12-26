"""Validated composition geometry, visual treatment and ASS caption styles."""
import math
import re
from fractions import Fraction

RATIOS = {"9:16":(9,16), "16:9":(16,9), "1:1":(1,1), "4:5":(4,5)}
COLORS = re.compile(r"#[0-9a-fA-F]{6}\Z")


def number(value, lo, hi, label):
    from .media import MediaError
    if type(value) not in (float,int) or not lo <= value <= hi:
        raise MediaError(f"{label} must be between {lo} and {hi}")
    return float(value)


def style(value):
    from .media import MediaError
    if not isinstance(value,dict) or set(value)-{"position","size_pct","color","outline_color","outline_width","bold","highlight_color","animation"}:
        raise MediaError("Invalid caption style")
    result = {}
    for k in ("color","outline_color","highlight_color"):
        if k in value:
            if not isinstance(value[k],str) or not COLORS.fullmatch(value[k]):
                raise MediaError("Use #RRGGBB colors")
            result[k] = value[k].upper()
    for k,choices in (("position",("top","center","bottom")),("animation",("none","fade"))):
        if k in value:
            if value[k] not in choices:
                raise MediaError(f"Invalid caption {k}")
            result[k] = value[k]
    if "size_pct" in value:
        result["size_pct"] = number(value["size_pct"],3,15,"Caption font size")
    if "outline_width" in value:
        result["outline_width"] = number(value["outline_width"],0,5,"Caption outline width")
    if "bold" in value:
        if type(value["bold"]) is not bool:
            raise MediaError("Caption bold must be boolean")
        result["bold"] = value["bold"]
    return result


def plain_text(text):
    from .media import MediaError
    if not isinstance(text,str) or not 1 <= len(text.strip()) <= 300 or any(ord(c)<32 or c in "{}\\" for c in text):
        raise MediaError("Text requires 1–300 plain characters, without control or ASS markup")
    return text


def emphasis(value, text):
    from .media import MediaError
    if (not isinstance(value,list) or len(value)>50 or any(type(i) is not int or not 0<=i<len(text.split()) for i in value)
            or len(set(value)) != len(value)):
        raise MediaError("Emphasis must contain unique zero-based word indices in the text")
    return sorted(value)


def word_timings(value,text,start,end):
    """Validate explicitly supplied word intervals, never derive invented timing."""
    from .media import MediaError
    if not isinstance(value,list) or len(value)>50:
        raise MediaError("Provide up to 50 explicit word timings per text")
    result=[]
    previous=start
    last_index=-1
    for word in value:
        if not isinstance(word,dict) or set(word)!={"index","start_ms","end_ms"}:
            raise MediaError("Word timing requires index, start_ms and end_ms")
        i,a,b=(word[k] for k in ("index","start_ms","end_ms"))
        if any(type(v) is not int for v in (i,a,b)) or not last_index<i<len(text.split()) or not previous<=a<b<=end:
            raise MediaError("Word timings must be ordered, non-overlapping and within the caption")
        result.append(word)
        previous,last_index=b,i
    return result


def timed_events(event, frame_of):
    """Split one caption into output-frame highlight states at explicit word boundaries."""
    words=event.get("word_timings",[])
    if not words:
        return [event]
    start,end=event["output_start_frame"],event["output_end_frame"]
    parts=[]
    static=set(event.get("emphasis",[]))
    cursor=start
    for word in words:
        a=max(cursor,start,frame_of(word["start_ms"]))
        b=min(end,frame_of(word["end_ms"]))
        if a>=b:
            continue
        if cursor<a:
            parts.append({**event,"output_start_frame":cursor,"output_end_frame":a,"emphasis":sorted(static)})
        parts.append({**event,"output_start_frame":a,"output_end_frame":b,
                      "emphasis":sorted(static|{word["index"]}),"active_word_index":word["index"]})
        cursor=b
    if cursor<end:
        parts.append({**event,"output_start_frame":cursor,"output_end_frame":end,"emphasis":sorted(static)})
    return parts


def validate(recipe,duration_ms):
    from .media import MediaError
    if not isinstance(recipe,dict) or set(recipe)-{"aspect_ratio","fit","caption_style","overlays"}:
        raise MediaError("Video accepts aspect_ratio, fit, caption_style and overlays")
    result={}
    if "aspect_ratio" in recipe:
        if not isinstance(recipe["aspect_ratio"],str) or recipe["aspect_ratio"] not in RATIOS:
            raise MediaError("Use 9:16, 16:9, 1:1 or 4:5")
        result["aspect_ratio"]=recipe["aspect_ratio"]
    if "fit" in recipe:
        if recipe["fit"] not in ("contain","cover"):
            raise MediaError("Fit must be contain or cover")
        result["fit"]=recipe["fit"]
    if "caption_style" in recipe:
        result["caption_style"]=style(recipe["caption_style"])
    if "overlays" in recipe:
        overlays=recipe["overlays"]
        if not isinstance(overlays,list) or len(overlays)>32:
            raise MediaError("Provide up to 32 output-timed overlays")
        result["overlays"]=[]
        for o in overlays:
            if not isinstance(o,dict) or not {"start_ms","end_ms","text"}<=set(o) or set(o)-{"start_ms","end_ms","text","style","emphasis","word_timings"}:
                raise MediaError("Overlay requires output start_ms/end_ms and text")
            a,b=o["start_ms"],o["end_ms"]
            if type(a) is not int or type(b) is not int or not 0<=a<b<=duration_ms:
                raise MediaError("Overlay timing must be within the composition")
            out={"start_ms":a,"end_ms":b,"text":plain_text(o["text"])}
            if "style" in o:
                out["style"]=style(o["style"])
            if "emphasis" in o:
                out["emphasis"]=emphasis(o["emphasis"],out["text"])
            if "word_timings" in o:
                out["word_timings"]=word_timings(o["word_timings"],out["text"],a,b)
            result["overlays"].append(out)
        if sum(len(o.get("word_timings",[])) for o in result["overlays"])>200:
            raise MediaError("Composition exceeds 200 overlay word timings")
    return result


def segment_options(segment):
    from .media import MediaError
    result={}
    if "crop" in segment:
        rect=segment["crop"]
        if not isinstance(rect,dict) or set(rect)!={"x","y","width","height"}:
            raise MediaError("Crop requires normalized x, y, width and height")
        rect={k:number(v,0 if k in ("x","y") else .1,1,k) for k,v in rect.items()}
        if Fraction(str(rect["x"]))+Fraction(str(rect["width"]))>1 or Fraction(str(rect["y"]))+Fraction(str(rect["height"]))>1:
            raise MediaError("Crop must remain inside the displayed source frame")
        result["crop"]=rect
    if "focus" in segment:
        focus=segment["focus"]
        if not isinstance(focus,dict) or set(focus)!={"x","y"}:
            raise MediaError("Focus requires normalized x and y")
        result["focus"]={k:number(v,0,1,k) for k,v in focus.items()}
    if "color" in segment:
        grade=segment["color"]
        ranges={"brightness":(-.25,.25),"exposure":(-1,1),"contrast":(.5,1.5),
                "saturation":(0,2),"temperature":(-1,1),"sharpness":(0,1.5)}
        if not isinstance(grade,dict) or set(grade)-set(ranges)-{"monochrome"}:
            raise MediaError("Invalid color correction")
        result["color"]={k:number(v,*ranges[k],k) for k,v in grade.items() if k in ranges}
        if "monochrome" in grade:
            if type(grade["monochrome"]) is not bool:
                raise MediaError("Monochrome must be boolean")
            result["color"]["monochrome"]=grade["monochrome"]
    return result


def prepare(profile, recipe):
    if not recipe:
        return
    if "aspect_ratio" in recipe:
        a,b=RATIOS[recipe["aspect_ratio"]]
        scale=max(2,2*(max(profile["width"],profile["height"])//(2*max(a,b))))
        profile.update(width=a*scale,height=b*scale)
    profile["video"]=recipe
    for overlay in recipe.get("overlays",[]):
        a=math.ceil(overlay["start_ms"]*profile["fps"]/1000)
        b=min(profile["output_frames"],math.ceil(overlay["end_ms"]*profile["fps"]/1000))
        if a<b:
            profile["caption_timeline"].extend(timed_events(
                {**overlay,"output_start_frame":a,"output_end_frame":b,"overlay":True},
                lambda ms:math.ceil(ms*profile["fps"]/1000)))


def geometry(segment, recipe, w,h):
    filters=[]
    crop=segment.get("crop")
    if crop:
        x,y,cw,ch=(crop[k] for k in ("x","y","width","height"))
        filters.append(f"crop=w='max(2,trunc(iw*{cw}/2)*2)':h='max(2,trunc(ih*{ch}/2)*2)':x='min(iw-ow,iw*{x})':y='min(ih-oh,ih*{y})'")
    if recipe.get("fit")=="cover":
        x,y=(segment.get("focus",{"x":.5,"y":.5})[k] for k in ("x","y"))
        filters.extend([f"crop=w='max(2,trunc(min(iw,ih*{w}/{h})/2)*2)':h='max(2,trunc(min(ih,iw*{h}/{w})/2)*2)':x='max(0,min(iw-ow,iw*{x}-ow/2))':y='max(0,min(ih-oh,ih*{y}-oh/2))'",
                        f"scale={w}:{h}"])
    else:
        filters.extend([f"scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2",
                        f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2"])
    return ",".join(filters)


def grade(segment):
    g=segment.get("color",{})
    if not g:
        return ""
    filters=[]
    if g.get("exposure"):
        filters.append(f"exposure=exposure={g['exposure']}")
    if g.get("temperature"):
        t=g["temperature"]*.12
        filters.append(f"colorbalance=rs={t}:bs={-t}:rm={t}:bm={-t}:rh={t}:bh={-t}")
    filters.append(f"eq=brightness={g.get('brightness',0)}:contrast={g.get('contrast',1)}:saturation={0 if g.get('monochrome') else g.get('saturation',1)}")
    if g.get("sharpness"):
        filters.append(f"unsharp=5:5:{g['sharpness']}:5:5:0")
    return ","+",".join(filters)


def suggest_focus(source_id,start_ms,end_ms,analysis_id=None):
    """Read-only, static subject center from stored M7 framing candidates."""
    from .media import MediaError,_get
    from .models import SourceAsset,AssetAnalysis,Job
    source=_get(SourceAsset,source_id)
    if type(start_ms) is not int or type(end_ms) is not int or not 0<=start_ms<end_ms<=source.duration_ms:
        raise MediaError("Use an interval within the source")
    rows=source.analyses.filter(job__state=Job.State.SUCCEEDED)
    row=_get(AssetAnalysis,analysis_id) if analysis_id else rows.order_by("-number").first()
    if row and (row.source_id!=source.id or not rows.filter(pk=row.id).exists()):
        raise MediaError("Analysis must be completed and belong to this source")
    events=row.result.get("intelligence",{}).get("events",[]) if row else []
    candidates=[e for e in events if e.get("type")=="framing" and start_ms<=e.get("peak_ms",-1)<end_ms
                and all(type(e.get("signals",{}).get(k)) in (int,float) and 0<=e["signals"][k]<=1 for k in ("center_x","center_y"))]
    if candidates:
        candidate=min(candidates,key=lambda e:(abs(e["peak_ms"]-(start_ms+end_ms)/2),e["id"]))
        return {"focus":{"x":candidate["signals"]["center_x"],"y":candidate["signals"]["center_y"]},
                "analysis_id":str(row.id),"event_id":candidate["id"],"state":"static_candidate"}
    return {"focus":{"x":.5,"y":.5},"analysis_id":str(row.id) if row else None,
            "state":"center_fallback","note":"No off-center framing evidence within this interval; inspect the preview."}


def ass_color(rgb):
    return "&H00"+rgb[5:7]+rgb[3:5]+rgb[1:3]


def event_text(event, base_style, fps):
    """Build overrides solely from validated values; text itself is plain."""
    effective={**base_style,**event.get("style",{})}
    prefix=""
    if effective.get("animation")=="fade" and not event.get("word_timings"):
        duration=(event["output_end_frame"]-event["output_start_frame"])*1000/fps
        fade=min(150,int(duration/3))
        prefix="{\\fad("+str(fade)+","+str(fade)+")}"
    text=event["text"]
    indices=set(event.get("emphasis",[]))
    if indices:
        words=text.split()
        for i in indices:
            words[i]="{\\c"+"&H"+ass_color(effective.get("highlight_color","#FFD54F"))[4:]+"&}"+words[i]+"{\\c}"
        text=" ".join(words)
    return prefix+text
