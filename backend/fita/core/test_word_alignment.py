"""Word-level recognition remains local and old transcript pages remain readable."""
from types import SimpleNamespace as Record
from unittest.mock import patch

from django.test import SimpleTestCase, TestCase

from . import analysis
from .models import Collection, Project, SourceAsset, AssetAnalysis, Job
from .transcribe import serialize_segment


def word(text, start, end, probability=.9):
    return Record(word=text, start=start, end=end, probability=probability)


class WordAlignmentTests(SimpleTestCase):
    def test_alignment_in_original_clock(self):
        segment = Record(start=.24, end=2.8, text=" Hello, Rafael!",
                         words=[word(" Hello,", .24, .78), word(" Rafael!", .82, 1.4)])
        self.assertEqual(serialize_segment(segment, 3000, True), {
            "start_ms": 240, "end_ms": 2800, "text": "Hello, Rafael!",
            "words": [
                {"text": "Hello,", "start_ms": 240, "end_ms": 780, "probability": .9},
                {"text": "Rafael!", "start_ms": 820, "end_ms": 1400, "probability": .9},
            ]
        })
        self.assertNotIn("words", serialize_segment(segment, 3000, False))

    def test_invalid_bounds_are_skipped(self):
        segment = Record(start=-.2, end=2.5, text=" Test",
                         words=[word(" Test", -.1, 2.5), word("bad", 2.0, 2.8),
                                word("missing", None, 1.0), word("NaN", float("nan"), 1.0)])
        self.assertEqual(serialize_segment(segment, 2000, True)["words"],
                         [{"text": "Test", "start_ms": 0, "end_ms": 2000, "probability": .9}])


class WordPageTests(TestCase):
    def test_legacy_and_word_aligned_analyses(self):
        c = Collection.objects.create(name="Words")
        p = Project.objects.create(collection=c, name="Test")
        s = SourceAsset.objects.create(project=p, name="test.mov", duration_ms=2000,
                                       size_bytes=1, mime_type="video/mp4", width=160, height=90, has_audio=True)
        self.assertTrue(analysis.analysis_profile()["word_timestamps"])
        phrase = {"text": "Hello", "start_ms": 200, "end_ms": 900}
        old = AssetAnalysis.objects.create(source=s, number=1, profile={}, result={
            "transcript": {"language": "en", "status": "completed", "segments": [phrase]}})
        newer = AssetAnalysis.objects.create(source=s, number=2, profile=analysis.analysis_profile(), result={
            "transcript": {"language": "en", "status": "completed", "segments": [
                {**phrase, "words": [{"text": "Hello", "start_ms": 210, "end_ms": 800, "probability": .95}]}]}})
        for version in (old, newer):
            Job.objects.create(analysis=version, kind="source_analysis", state=Job.State.SUCCEEDED)
        self.assertEqual(analysis.transcript_page(old.pk)["word_timing"], "unavailable")
        page = analysis.transcript_page(newer.pk, 0, 1)
        self.assertEqual(page["word_timing"], "estimated")
        self.assertEqual(page["segments"][0]["words"][0]["start_ms"], 210)
        self.assertEqual(analysis.transcript_page(newer.pk, 1, 1)["segments"], [])
        old.refresh_from_db()
        self.assertNotIn("words", old.result["transcript"]["segments"][0])
