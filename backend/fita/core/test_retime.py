"""M9 first slice: source/output mapping and real diagnostic retimed renders."""
from django.test import SimpleTestCase

from . import editorial, audio_processing, media


class RetimeTests(SimpleTestCase):
    def test_source_map_captions_and_ducking(self):
        segments = [
            {"source_id": "a", "start_ms": 1000, "end_ms": 3000, "speed": 2,
             "freeze_ms": 500, "captions": [{"start_ms": 1400, "end_ms": 2600, "text": "Test"}]},
            {"source_id": "b", "start_ms": 0, "end_ms": 1000, "speed": .5},
        ]
        self.assertEqual([editorial.segment_duration_ms(s) for s in segments], [1500, 2000])
        frozen = {"version": 1, "segments": [
            {"speech_intervals": [[400, 1600]]}, {"speech_intervals": [[100, 300]]}],
            "ducking": audio_processing.validate_ducking({"attack_ms": 10, "release_ms": 10})}
        for fps in (8, 12, 24):
            plan = editorial.plan(segments, fps)
            self.assertEqual(plan["timeline_quantization"], "cumulative_retime_v2")
            self.assertEqual(plan["output_frames"], int(3.5 * fps))
            first = plan["timeline"][0]
            self.assertEqual(first["source_playback_frames"], fps)
            self.assertEqual(first["output_end_frame"], int(fps * 1.5))
            caption = plan["caption_timeline"][0]
            self.assertGreaterEqual(caption["output_start_frame"], .2 * fps)
            self.assertLessEqual(caption["output_end_frame"], fps)
            duck = audio_processing.rendition_plan(frozen, plan["timeline"], fps)["ducking"]
            self.assertEqual(duck["output_speech_intervals"], [[200, 800], [1700, 2100]])

    def test_validation(self):
        for invalid in ({"speed": 0}, {"speed": 2.1}, {"speed": True},
                        {"speed": float("nan")}, {"speed": "2"}, {"freeze_ms": -1},
                        {"freeze_ms": 10001}, {"freeze_ms": 1.2}):
            with self.assertRaises(media.MediaError):
                editorial.validate_retime(invalid)
        self.assertEqual(editorial.validate_retime({"speed": 2, "freeze_ms": 500}),
                         {"speed": 2.0, "freeze_ms": 500})
