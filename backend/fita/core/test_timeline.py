"""Regression coverage for frame/audio clocks introduced by M7 beat snapping."""
from django.test import SimpleTestCase
from . import editorial, music


class TimelineTests(SimpleTestCase):
    def test_cumulative_beat_boundaries_at_multiple_frame_rates(self):
        beats_ms = [1022, 2020, 3030, 4029, 5027, 6026, 7024, 8022, 9021]
        starts = [0, *beats_ms[:-1]]
        segments = [{"source_id": str(i), "start_ms": 0, "end_ms": b-a}
                    for i, (a,b) in enumerate(zip(starts, beats_ms))]
        for fps in (8, 12, 24, 30):
            result = editorial.plan(segments, fps)
            self.assertEqual(result["output_frames"], editorial.nearest_frame(beats_ms[-1], fps))
            self.assertEqual(result["timeline_quantization"], "cumulative_nearest_v1")
            previous = 0
            for cut, intended in zip(result["timeline"], beats_ms):
                self.assertEqual(cut["output_start_frame"], previous)
                self.assertGreater(cut["output_end_frame"], previous)
                previous = cut["output_end_frame"]
                self.assertLessEqual(abs(previous*1000-intended*fps), 500)
            if fps == 8:
                self.assertEqual(result["output_frames"], 72)

    def test_short_segments_at_low_fps_are_not_dropped(self):
        segments = [{"source_id": str(i), "start_ms": 0, "end_ms": ms}
                    for i, ms in enumerate((2000, 100, 100, 100))]
        result = editorial.plan(segments, 2)
        self.assertEqual(result["output_frames"], 5)
        self.assertEqual([s["output_end_frame"] for s in result["timeline"]], [2,3,4,5])
        result = editorial.plan(segments[1:], 1)
        self.assertEqual(result["output_frames"], 3)
        self.assertEqual([s["output_end_frame"] for s in result["timeline"]], [1,2,3])

    def test_music_cues_clamped_to_actual_frame_duration(self):
        track = {"music_id":"diagnostic", "start_ms":0, "end_ms":9021,
                 "output_start_ms":0, "output_end_ms":9021, "loop":False,
                 "gain_db":-3, "fade_in_ms":70, "fade_out_ms":150}
        plan = music.plan({"background":track}, 72, 8)
        self.assertEqual(plan["output_samples"], 432000)
        self.assertEqual(plan["background"]["output_end_sample"], 432000)
        self.assertEqual(plan["background"]["play_samples"], 432000)
        late = dict(track, output_start_ms=9010)
        plan = music.plan({"backgrounds":[track, late]}, 72, 8)
        self.assertEqual(len(plan["backgrounds"]), 1)
        self.assertNotIn("background", music.plan({"background":late}, 72, 8))
