"""Independent, bounded original-audio placements on the edited sample clock."""
from .music import SAMPLE_RATE


def validate(cues, project_id, duration_ms, default_gain=0):
    from .media import MediaError, _get
    from .models import SourceAsset, AssetAnalysis, Job
    from .music import validate_gain
    from .audio_processing import validate_treatment

    if not isinstance(cues, list) or len(cues) > 16 or project_id is None:
        raise MediaError("Dialogue accepts up to 16 project-local source placements")
    output = []
    previous_end = 0
    keys = {"source_id", "start_ms", "end_ms", "output_start_ms", "source_gain_db",
            "fade_in_ms", "fade_out_ms", "audio_treatment", "analysis_id"}
    for cue in cues:
        if (not isinstance(cue, dict) or set(cue) - keys
                or not {"source_id", "start_ms", "end_ms", "output_start_ms"} <= set(cue)):
            raise MediaError("Dialogue requires source_id, start_ms, end_ms and output_start_ms")
        source = _get(SourceAsset, cue["source_id"])
        if source.project_id != project_id or not source.has_audio:
            raise MediaError("Dialogue requires an audio-bearing source in this project")
        a, b, start = (cue[k] for k in ("start_ms", "end_ms", "output_start_ms"))
        if (any(type(v) is not int for v in (a, b, start))
                or not 0 <= a < b <= source.duration_ms
                or b-a < 50 or start < previous_end or start+b-a > duration_ms):
            raise MediaError("Dialogue placements must be ordered, non-overlapping, at least 50 ms, and within the edit")
        item = {"source_id": str(source.id), "start_ms": a, "end_ms": b,
                "output_start_ms": start, "source_gain_db": validate_gain(cue.get("source_gain_db", default_gain))}
        length = b-a
        for k in ("fade_in_ms", "fade_out_ms"):
            val = cue.get(k, 0)
            if type(val) is not int or not 0 <= val <= length:
                raise MediaError("Dialogue fades must fit the placement")
            item[k] = val
        if item["fade_in_ms"]+item["fade_out_ms"] > length:
            raise MediaError("Dialogue fades may not overlap")
        if "analysis_id" in cue:
            row = _get(AssetAnalysis, cue["analysis_id"])
            if row.source_id != source.id or not Job.objects.filter(analysis=row, state=Job.State.SUCCEEDED).exists():
                raise MediaError("Dialogue analysis must be completed and belong to this source")
            item["analysis_id"] = str(row.id)
        if "audio_treatment" in cue:
            item["audio_treatment"] = validate_treatment(cue["audio_treatment"], partial=True)
        output.append(item)
        previous_end = start+length
    return output


def plan(cues, total):
    result = []
    for index, cue in enumerate(cues):
        start = cue["output_start_ms"] * 48
        count = min(total-start, (cue["end_ms"]-cue["start_ms"])*48)
        if count > 0:
            result.append({**cue, "cue_index": index, "output_start_sample": start,
                           "output_end_sample": start+count, "play_samples": count})
    return result


def append_inputs(args, filters, plan, input_index):
    from .media import source_path, INPUT_OPTIONS
    from .audio_processing import source_filters
    labels = []
    total = plan["output_samples"]
    treatments = plan.get("processing", {}).get("dialogue", [])
    for index, cue in enumerate(plan.get("dialogue", [])):
        count = cue["play_samples"]
        args.extend([*INPUT_OPTIONS, "-ss", f'{cue["start_ms"]/1000:.3f}', "-t", f"{count/SAMPLE_RATE:.9f}",
                     "-threads", "1", "-i", str(source_path(cue["source_id"]))])
        treatment = source_filters(treatments[cue["cue_index"]]) if treatments else ""
        chain = (f"[{input_index+index}:a:0]aresample={SAMPLE_RATE}:async=1:first_pts=0,"
                 f"aformat=sample_fmts=fltp:channel_layouts=stereo{treatment},"
                 f"apad=whole_len={count},atrim=end_sample={count},asetpts=N/SR/TB,"
                 f"volume={cue['source_gain_db']}dB")
        fade_in = min(count, cue["fade_in_ms"]*48)
        fade_out = min(count-fade_in, cue["fade_out_ms"]*48)
        if fade_in:
            chain += f",afade=t=in:ss=0:ns={fade_in}"
        if fade_out:
            chain += f",afade=t=out:ss={count-fade_out}:ns={fade_out}"
        if cue["output_start_sample"]:
            chain += f",adelay={cue['output_start_sample']}S:all=1"
        label = f"dialogue{index}"
        filters.append(f"{chain},apad=whole_len={total},atrim=end_sample={total},asetpts=N/SR/TB[{label}]")
        labels.append(label)
    return labels
