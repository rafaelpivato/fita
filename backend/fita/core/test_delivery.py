from types import SimpleNamespace
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch, MagicMock

from django.test import TestCase, SimpleTestCase

from . import analysis, delivery, transcribe
from .models import AssetAnalysis, Collection, Job, Project, SourceAsset


def phrase(texts, start, gap=0):
    words = [{"text": text, "start_ms": start+i*(200+gap),
              "end_ms": start+i*(200+gap)+200, "probability": .87}
             for i, text in enumerate(texts)]
    return {"text": " ".join(texts), "start_ms": words[0]["start_ms"],
            "end_ms": words[-1]["end_ms"], "words": words}


class DeliveryTests(TestCase):
    def setUp(self):
        self.source = SourceAsset.objects.create(project=Project.objects.create(
            collection=Collection.objects.create(name="Recordings"), name="Proposal"),
            name="proposal.mp4", size_bytes=5, sha256="b"*64, mime_type="video/mp4",
            duration_ms=180_000, width=160, height=90, has_audio=True)

    def record(self, segments, language="pt", status="completed", silences=()):
        row = AssetAnalysis.objects.create(source=self.source, number=self.source.analyses.count()+1,
            profile=analysis.analysis_profile(), result={"transcript":{"status":status,
            "language":language, "segments":segments}, "silences":list(silences),
            "audio_quality":{"state":"completed","speech_rms_dbfs":-19.0,"peak_dbfs":-2.0}})
        Job.objects.create(analysis=row, kind="source_analysis", state="succeeded")
        return row

    def test_portuguese_repetitions_and_pauses_are_hint_not_rating(self):
        row = self.record([phrase(["Olá,", "meu", "nome", "é", "Rafael."], 100),
                           phrase(["Olá", "meu", "nome", "é", "Rafael", "ahn", "um", "teste."], 2400)],
                          silences=[{"start_ms": 1100, "end_ms": 2400}])
        before = row.result.copy()
        result = delivery.inspect(row.pk, end_ms=6000)
        self.assertEqual(result["word_timing"], "estimated")
        self.assertEqual(result["take_count"], 2)
        self.assertEqual(result["takes"][0]["start_ms"], 100)
        self.assertEqual(result["takes"][1]["end_ms"], 4000)
        self.assertEqual(result["takes"][0]["observed_words_per_minute"], 300.0)
        self.assertEqual(result["takes"][0]["mean_recognition_probability"], .87)
        self.assertEqual(result["pause_candidates"][0]["acoustic_silence_overlap_ms"], 1300)
        repeat = result["repeated_phrases"][0]
        self.assertEqual(repeat["normalized_text"], "olá meu nome é rafael")
        self.assertEqual(repeat["occurrences"], [{"start_ms":100,"end_ms":1100},
                                                  {"start_ms":2400,"end_ms":3400}])
        self.assertEqual([x["text"] for x in result["possible_fillers"]], ["ahn"])
        self.assertEqual(result["source_audio_level"]["speech_rms_dbfs"], -19.0)
        row.refresh_from_db()
        self.assertEqual(row.result,before)
        self.assertEqual(Job.objects.count(),1)

    def test_partial_restart_and_two_distinct_languages(self):
        row = self.record([phrase(["Um,", "I", "can", "help"], 200),
                           phrase(["I", "can", "help", "you", "ship", "quickly"], 2100),
                           phrase(["I", "can", "help", "you", "ship", "quickly"], 5000)], "en")
        result = delivery.inspect(row.pk, end_ms=8000)
        self.assertEqual(result["take_count"], 3)
        self.assertEqual([x["text"] for x in result["possible_fillers"]], ["Um,"])
        self.assertTrue(any(x["word_count"] == 6 and x["occurrence_count"] == 2
                            for x in result["repeated_phrases"]))
        self.assertTrue(any(x["normalized_text"] == "i can help" and x["occurrence_count"] == 3
                            for x in result["repeated_phrases"]))

    def test_legacy_partial_no_audio_and_pagination(self):
        coarse = {"text":"Um teste sem alinhamento.","start_ms":400,"end_ms":1600}
        legacy = self.record([coarse])
        result = delivery.inspect(legacy.pk, end_ms=3000)
        self.assertEqual(result["word_timing"], "unavailable")
        self.assertEqual(result["takes"][0]["timing"], "segment")
        self.assertIsNone(result["takes"][0]["mean_recognition_probability"])
        self.assertEqual(result["repeated_phrases"], [])
        mixed = self.record([coarse, phrase(["Um", "outro", "teste"], 2400)])
        self.assertEqual(delivery.inspect(mixed.pk)["word_timing"], "partial")
        silent = self.record([], None, "silent_audio")
        result = delivery.inspect(silent.pk)
        self.assertEqual(result["take_count"], 0)
        self.assertEqual(result["window"]["next_start_ms"], 120000)
        self.assertEqual(delivery.inspect(silent.pk,120000)["window"]["next_start_ms"], None)
        with self.assertRaisesRegex(analysis.AnalysisError,"120 seconds"):
            delivery.inspect(silent.pk,0,120001)
        with self.assertRaises(analysis.AnalysisError):
            delivery.inspect(silent.pk,0,1000,50)

    def test_pauses_are_not_confused_with_acoustic_silence_and_no_fake_words(self):
        row = self.record([phrase(["I", "can", "help"], 100, gap=400),
                           {"text":"missing", "start_ms":2000,"end_ms":2300},
                           phrase(["you", "now", "please"], 2400)], "en")
        result = delivery.inspect(row.pk, end_ms=4000)
        self.assertEqual(result["pause_candidates"][0]["duration_ms"],400)
        self.assertEqual(result["pause_candidates"][0]["acoustic_silence_overlap_ms"],0)
        self.assertFalse(result["pause_candidates"][0]["take_boundary_candidate"])
        self.assertFalse(any("missing" in g["normalized_text"] for g in result["repeated_phrases"]))

    def test_language_versioning_and_active_job_conflict(self):
        previous = self.record([phrase(["Olá"], 100)])
        first = analysis.queue_analysis(self.source.pk, language="pt-BR")
        self.assertEqual(first["language_requested"],"pt")
        self.assertEqual(analysis.queue_analysis(self.source.pk)["id"],first["id"])
        with self.assertRaisesRegex(analysis.AnalysisError,"already queued or running"):
            analysis.queue_analysis(self.source.pk, language="en")
        with self.assertRaisesRegex(ValueError,"Language must"):
            analysis.queue_analysis(self.source.pk, language="xx")
        Job.objects.filter(pk=first["job_id"]).update(state="failed")
        second = analysis.queue_analysis(self.source.pk)
        self.assertEqual(second["profile"]["transcription_language"],"pt")
        Job.objects.filter(pk=second["job_id"]).update(state="failed")
        third = analysis.queue_analysis(self.source.pk, language="auto")
        self.assertEqual(third["profile"]["transcription_language"],"auto")
        self.assertEqual(analysis.transcript_page(previous.pk)["language_requested"],"auto")
        self.assertEqual(self.source.analyses.count(),4)


class WhisperLanguageTests(SimpleTestCase):
    def test_language_is_passed_to_whisper_without_download(self):
        for language, expected in (("auto", None), ("pt", "pt"), ("en", "en")):
            with self.subTest(language=language), tempfile.TemporaryDirectory() as tmp:
                output = Path(tmp)/"result.json"
                model = MagicMock()
                model.transcribe.return_value = ([], SimpleNamespace(language=expected))
                faster = SimpleNamespace(WhisperModel=MagicMock(return_value=model))
                onnx = SimpleNamespace(disable_telemetry_events=lambda:None)
                with patch.dict(sys.modules, {"faster_whisper":faster,"onnxruntime":onnx}), \
                     patch.object(transcribe,"pcm_samples",return_value=[]), \
                     patch.object(sys,"argv",["transcribe","audio.wav",str(output),tmp,"tiny","2","1000","words",language]):
                    transcribe.main()
                self.assertEqual(model.transcribe.call_args.kwargs["language"],expected)
                self.assertIn('"language_requested": "'+language+'"',output.read_text())
