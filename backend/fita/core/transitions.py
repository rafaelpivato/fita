"""Join normalized clip streams using explicit overlap frame/sample counts."""
from .music import SAMPLE_RATE

FFMPEG = {"dissolve":"fade", "slide_left":"slideleft", "slide_right":"slideright"}


def join(filters, timeline, fps, has_audio, video_label, audio_label):
    previous_v="v0"
    previous_a="a0"
    for i in range(1,len(timeline)):
        segment=timeline[i]
        overlap=segment.get("transition_in_frames",0)
        v=f"transition_v{i}"
        a=f"transition_a{i}"
        if overlap:
            kind=FFMPEG[timeline[i-1]["transition_out"]["type"]]
            # xfade offset is absolute time in the accumulated left stream.
            offset=segment["output_start_frame"]/fps
            duration=overlap/fps
            filters.append(f"[{previous_v}][v{i}]xfade=transition={kind}:duration={duration:.9f}:offset={offset:.9f},"
                           f"settb=1/{fps},setpts=N,fps={fps}[{v}]")
            if has_audio:
                samples=round(overlap*SAMPLE_RATE/fps)
                filters.append(f"[{previous_a}][a{i}]acrossfade=ns={samples}:c1=tri:c2=tri,asetpts=N/SR/TB[{a}]")
        else:
            filters.append(f"[{previous_v}][v{i}]concat=n=2:v=1:a=0,settb=1/{fps},setpts=N,fps={fps}[{v}]")
            if has_audio:
                filters.append(f"[{previous_a}][a{i}]concat=n=2:v=0:a=1,asetpts=N/SR/TB[{a}]")
        previous_v=v
        previous_a=a
    filters.append(f"[{previous_v}]format=yuv420p[{video_label}]")
    if has_audio:
        filters.append(f"[{previous_a}]anull[{audio_label}]")
