"""Deterministic signal and database tests; no external API or media downloads."""
import tempfile
import wave
from pathlib import Path
from django.test import TransactionTestCase, SimpleTestCase, override_settings
import cv2 as cv
import numpy as np

from . import analysis, detectors, intelligence, jobs, media, music_analysis
from .models import AssetAnalysis, Job, MusicAsset, SourceAsset


class Signals(SimpleTestCase):
    def test_camera_and_local_motion(self):
        rng=np.random.default_rng(42)
        a=rng.integers(0,256,(160,240),dtype=np.uint8)
        a=cv.GaussianBlur(a,(3,3),0)
        self.assertEqual(detectors.motion(cv,a,a)[:2],(0.,0.))
        b=cv.warpAffine(a,np.float32([[1,0,8],[0,1,0]]),(240,160))
        subject,camera,cut,method=detectors.motion(cv,a,b)
        self.assertGreater(camera,.4)
        self.assertLess(subject,.35)
        self.assertEqual(method,"compensated")
        self.assertFalse(cut)
        c=a.copy()
        c[35:110,60:155]=255-c[35:110,60:155]
        subject,camera,_,_=detectors.motion(cv,a,c)
        self.assertGreater(subject,.45)
        self.assertLess(camera,.35)

    def test_merge_rank_and_bounds(self):
        events=detectors.Events(4000,5)
        for t in (200,250,300,2000,2100):
            events.add("subject_motion",t,.8)
        events.add("facial_change",250,.9)
        events.add("camera_motion",1000,1)
        events.add("blur",3500,1)
        result=events.result()
        self.assertLessEqual(len(result),5)
        self.assertTrue(all(0<=e["start_ms"]<=e["peak_ms"]<e["end_ms"]<=4000 for e in result))
        ranked=detectors.rank_highlights(result)
        self.assertEqual(len(ranked),2)
        self.assertIn("facial_change",ranked[0]["types"])
        self.assertIn("subject_motion",ranked[0]["types"])
        self.assertFalse(any("camera_motion" in r["types"] for r in ranked))

    def test_acoustic_peak_and_uncertain_silence(self):
        with tempfile.TemporaryDirectory() as t:
            path=Path(t)/"test.wav"
            a=np.zeros(32000,dtype="<i2")
            a[16000:16800]=10000
            with wave.open(str(path),"wb") as w:
                w.setparams((1,2,16000,0,"NONE","not compressed"));w.writeframes(a.tobytes())
            events=detectors.Events(2000)
            self.assertEqual(detectors.source_audio(path,2000,events)["state"],"completed")
            self.assertTrue(any(abs(e["peak_ms"]-1000)<=50 for e in events.result()))
            with wave.open(str(path),"wb") as w:
                w.setparams((1,2,16000,0,"NONE","not compressed"));w.writeframes(bytes(64000))
            self.assertEqual(detectors.analyze_music(path,2000)["tempo_status"],"insufficient_signal")


class EvidenceQueries(TransactionTestCase):
    def setUp(self):
        c=media.create_collection("Local")
        self.project=media.create_project(c["id"],"Candidates")
        self.ids=[]
        for i in range(2):
            source=SourceAsset.objects.create(project_id=self.project["id"],name=f"Source {i}",size_bytes=4,
                sha256=str(i)*64,mime_type="video/mp4",duration_ms=4000,width=640,height=480)
            event={"id":"ev-0000","type":"subject_motion","start_ms":500,"peak_ms":1000,"end_ms":1500,"score":.9,"signals":{}}
            highlights=detectors.rank_highlights([event])
            data={"version":1,"events":[event],"highlights":highlights,"detectors":{"motion":{"state":"completed"}}}
            intelligence.enrich_frames(data,[{"index":0,"timestamp_ms":0},{"index":1,"timestamp_ms":1000}])
            row=AssetAnalysis.objects.create(source=source,number=1,profile={"intelligence":{"version":1}},result={"intelligence":data})
            Job.objects.create(analysis=row,kind="source_analysis",state=Job.State.SUCCEEDED)
            self.ids.append((str(source.id),str(row.id)))

    def test_pages_proposal_and_project_scope(self):
        s,a=self.ids[0]
        page=intelligence.page(a,types=["subject_motion"],min_score=.8)
        self.assertEqual(page["total"],1)
        self.assertEqual(page["events"][0]["frame_indices"],[0,1])
        self.assertEqual(intelligence.page(a,start_ms=2000,end_ms=3000)["total"],0)
        with self.assertRaises(analysis.AnalysisError):
            intelligence.page(a,types=["emotion"])
        result=intelligence.suggest(self.project["id"],target_ms=2000)
        self.assertEqual(result["duration_ms"],2000)
        self.assertNotEqual(result["segments"][0]["source_id"],result["segments"][1]["source_id"])
        self.assertEqual(media.validate_segments(media._uuid(self.project["id"]),result["segments"])[1],2000)
        with self.assertRaises(analysis.AnalysisError):
            intelligence.project_highlights(self.project["id"],[str(MusicAsset().id)])

    def test_music_job_version_and_silence(self):
        with tempfile.TemporaryDirectory() as t, override_settings(DATA_DIR=Path(t)):
            from .music import path
            asset=MusicAsset.objects.create(name="Diagnostic silence",size_bytes=32044,sha256="a"*64,mime_type="audio/wav",duration_ms=1000)
            file=path(asset.id);file.parent.mkdir(parents=True)
            with wave.open(str(file),"wb") as w:
                w.setparams((1,2,16000,0,"NONE","not compressed"));w.writeframes(bytes(32000))
            receipt=music_analysis.queue(asset.id)
            self.assertEqual(music_analysis.queue(asset.id)["id"],receipt["id"])
            jobs.process_job.call_local(receipt["job_id"])
            data=music_analysis.read(receipt["id"])
            self.assertEqual(data["tempo_status"],"insufficient_signal")
            self.assertFalse(data["partial"])
            self.assertEqual(music_analysis.queue(asset.id)["number"],2)
