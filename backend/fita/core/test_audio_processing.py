"""Diagnostic-only PCM signals, no musical content or external models."""
import subprocess
import tempfile
import wave
from pathlib import Path

import numpy as np
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TransactionTestCase, SimpleTestCase, override_settings

from . import audio_processing as ap, jobs, media, music, editorial
from .models import AssetAnalysis, EditVersion, Job


def wav(path, samples, rate=48000):
    with wave.open(str(path), "wb") as f:
        f.setparams((1,2,rate,0,"NONE","not compressed"))
        f.writeframes(np.round(np.clip(samples,-1,.9999)*32768).astype("<i2").tobytes())


def pcm(args):
    return np.frombuffer(subprocess.check_output(["ffmpeg","-v","error",*args,"-ac","1","-ar","48000","-f","s16le","-"], timeout=30),
                         dtype="<i2").astype(np.float64)/32768


def rms(samples):
    return float(np.sqrt(np.mean(samples**2)))


def frequency(samples, hz, a, b):
    values = samples[int(a*48000):int(b*48000)]
    return abs(np.dot(values,np.exp(-2j*np.pi*hz*np.arange(len(values))/48000)))*2/len(values)


class AudioEvidenceTests(SimpleTestCase):
    def test_waveform_evidence_and_filter(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root)/"noise.wav"
            rng = np.random.default_rng(8)
            t = np.arange(48000*3)/48000
            samples = rng.normal(0,.012,len(t))
            samples[48000:96000] += .06*np.sin(2*np.pi*431*t[48000:96000])
            wav(path,samples)
            evidence = ap.measure(path, {"status":"completed","segments":[{"start_ms":1000,"end_ms":2000}]},3000)
            self.assertEqual(evidence["state"],"completed")
            self.assertEqual(evidence["speech_intervals"],[[1000,2000]])
            self.assertAlmostEqual(evidence["noise_floor_dbfs"],ap.db(.012),delta=1.5)
            self.assertAlmostEqual(evidence["speech_rms_dbfs"],ap.db((.06**2/2+.012**2)**.5),delta=1.5)
            self.assertEqual(ap.measure(None,{},3000)["state"],"no_audio")
            chain=ap.source_filters({"denoise":"medium","noise_floor_dbfs":evidence["noise_floor_dbfs"],
                                     "normalization_gain_db":0,"compress":False})[1:]
            treated=pcm(["-i",str(path),"-af",chain])
            before=pcm(["-i",str(path)])
            self.assertEqual(len(treated),len(before))
            self.assertLess(rms(treated[12000:36000]),rms(before[12000:36000])*.8)
            self.assertGreater(frequency(treated,431,1.3,1.7),frequency(before,431,1.3,1.7)*.75)

    def test_denoise_does_not_shift_diagnostic_burst(self):
        with tempfile.TemporaryDirectory() as root:
            path=Path(root)/"burst.wav"
            rng=np.random.default_rng(2)
            signal=np.zeros(48000*2)
            signal[24000:26400]=rng.normal(0,.1,2400)
            wav(path,signal)
            chain=ap.source_filters({"denoise":"light","noise_floor_dbfs":-45,
                                     "normalization_gain_db":0,"compress":False})[1:]
            result=pcm(["-i",str(path),"-af",chain])
            lag=int(np.correlate(result[22000:30000],signal[24000:26400],mode="valid").argmax())-2000
            self.assertEqual(len(result),len(signal))
            self.assertLessEqual(abs(lag),1)

    def test_validation_and_output_clock(self):
        for bad in ({"denoise":"custom"},{"normalize":1},{"compress":"yes"}):
            with self.assertRaises(media.MediaError):
                ap.validate_treatment(bad)
        for bad in ({"depth_db":float("nan")},{"attack_ms":0},{"enabled":"yes"}):
            with self.assertRaises(media.MediaError):
                ap.validate_ducking(bad)
        segments=[{"source_id":"a","start_ms":0,"end_ms":1022},
                  {"source_id":"b","start_ms":0,"end_ms":998}]
        frozen={"version":1,"segments":[{"speech_intervals":[]},{"speech_intervals":[[100,998]]}],
                "ducking":ap.validate_ducking({})}
        p=editorial.plan(segments,8)
        self.assertEqual(ap.rendition_plan(frozen,p["timeline"],8)["ducking"]["output_speech_intervals"],[[1100,1998]])


class AudioRenderTests(TransactionTestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        override=override_settings(DATA_DIR=self.root)
        override.enable()
        self.addCleanup(override.disable)
        collection=media.create_collection("Diagnostic")
        self.project=media.create_project(collection["id"],"M8")
        self.ids=[]
        self.originals=[]
        for name,amp in (("quiet",.035),("loud",.22)):
            path=self.root/(name+".wav")
            t=np.arange(48000*2)/48000
            data=np.zeros_like(t)
            data[:48000]=amp*np.sin(2*np.pi*431*t[:48000])
            wav(path,data)
            video=self.root/(name+".mp4")
            subprocess.run(["ffmpeg","-v","error","-y","-f","lavfi","-i","color=blue:s=160x90:r=8",
                            "-i",str(path),"-t","2","-c:v","libx264","-threads","1","-pix_fmt","yuv420p","-c:a","aac",str(video)],
                           check=True, timeout=20)
            raw=video.read_bytes()
            asset=media.import_source(self.project["id"],SimpleUploadedFile(video.name,raw))
            self.ids.append(asset["id"])
            self.originals.append(raw)
            row=AssetAnalysis.objects.get(pk=asset["analysis"]["id"])
            row.result={"audio_quality":ap.measure(path,{"status":"completed","segments":[{"start_ms":0,"end_ms":1000}]},2000)}
            row.save(update_fields=["result"])
            Job.objects.filter(analysis=row).update(state=Job.State.SUCCEEDED,progress=100)
        tone=self.root/"diagnostic-tone.wav"
        wav(tone,.2*np.sin(2*np.pi*997*np.arange(48000*4)/48000))
        self.track=music.import_audio(SimpleUploadedFile(tone.name,tone.read_bytes()),True)
        self.segments=[{"source_id":i,"start_ms":0,"end_ms":2000} for i in self.ids]

    def test_auto_treatment_ducking_and_rendition_sync(self):
        proposal=ap.suggest(self.project["id"],self.segments)
        self.assertEqual(proposal["audio"]["treatment"]["denoise"],"auto")
        self.assertEqual(proposal["processing"]["segments"][0]["normalization_gain_db"],6)
        self.assertFalse(EditVersion.objects.exists())
        audio={"treatment":{"denoise":"off","normalize":True},"ducking":{"depth_db":15,"attack_ms":100,"release_ms":200},
               "background":{"music_id":self.track["id"],"gain_db":-6,"output_end_ms":4000}}
        edit=media.create_composition(self.project["id"],"M8 test",self.segments,audio)
        frozen=edit["audio_processing"]
        self.assertEqual(ap.inspect_mix(edit["id"])["processing"],frozen)
        audio_evidence=ap.inspect(frozen["segments"][0]["analysis_id"])
        self.assertEqual(audio_evidence["speech_intervals"],[[0,1000]])
        self.assertEqual(frozen["segments"][0]["normalization_gain_db"],6)
        self.assertLess(frozen["segments"][1]["normalization_gain_db"],0)
        self.assertTrue(all(s["analysis_id"] for s in frozen["segments"]))
        # A later analysis must not change this version's frozen parameters.
        row=AssetAnalysis.objects.filter(source_id=self.ids[0]).first()
        row.result={"audio_quality":{"state":"completed","speech_intervals":[]}}
        row.save(update_fields=["result"])
        for mode in ("preview","export"):
            receipt=media.queue_rendition(edit["id"],mode)
            plan=receipt["profile"]["audio"]
            self.assertEqual(plan["output_samples"],192000)
            self.assertEqual(plan["processing"]["ducking"]["output_speech_intervals"],[[0,1000],[2000,3000]])
            jobs.process_job.call_local(receipt["id"])
            job=Job.objects.get(pk=receipt["id"])
            self.assertEqual(job.state,Job.State.SUCCEEDED,job.error)
            samples=pcm(["-i",str(jobs.artifact_dir(job.id)/(mode+".mp4"))])
            bed_speech=frequency(samples,997,.3,.7)
            bed_pause=frequency(samples,997,1.5,1.8)
            self.assertGreater(bed_pause,bed_speech*4)
            self.assertGreater(frequency(samples,431,.3,.7),.043)
            self.assertLess(frequency(samples,431,2.3,2.7),.19)
            self.assertLess(max(abs(samples)),.99)
        self.assertEqual(EditVersion.objects.get(pk=edit["id"]).audio_processing,frozen)
        self.assertEqual([media.source_path(i).read_bytes() for i in self.ids],self.originals)
        old=media.create_composition(self.project["id"],"Legacy",self.segments)
        self.assertEqual(old["audio_processing"],{})

    def test_retimed_audio_hold_and_ducking(self):
        # The first two seconds become one second of moving footage + silent
        # half-second hold. The second clip plays at half speed.
        segments = [dict(self.segments[0], speed=2, freeze_ms=500,
                         captions=[{"start_ms":0,"end_ms":1000,"text":"Fast"}]),
                    dict(self.segments[1], speed=.5)]
        audio = {"treatment":{"denoise":"off","normalize":True},
                 "ducking":{"depth_db":15,"attack_ms":100,"release_ms":100},
                 "background":{"music_id":self.track["id"],"gain_db":-12,
                               "end_ms":4000,"loop":True,"output_end_ms":5500}}
        edit = media.create_composition(self.project["id"],"Retimed test",segments,audio)
        self.assertEqual(edit["duration_ms"],5500)
        for mode in ("preview","export"):
            receipt=media.queue_rendition(edit["id"],mode)
            profile=receipt["profile"]
            self.assertEqual(profile["output_frames"],int(5.5*profile["fps"]))
            self.assertEqual(profile["audio"]["output_samples"],264000)
            self.assertEqual(profile["audio"]["processing"]["ducking"]["output_speech_intervals"],
                             [[0,500],[1500,3500]])
            jobs.process_job.call_local(receipt["id"])
            job=Job.objects.get(pk=receipt["id"])
            self.assertEqual(job.state,Job.State.SUCCEEDED,job.error)
            samples=pcm(["-i",str(jobs.artifact_dir(job.id)/(mode+".mp4"))])
            self.assertAlmostEqual(len(samples)/48000,5.5,delta=.04)
            self.assertGreater(frequency(samples,431,.12,.32),.035)
            self.assertLess(frequency(samples,431,1.15,1.35),.008)
            self.assertGreater(frequency(samples,431,1.8,2.6),.10)
        self.assertEqual([media.source_path(i).read_bytes() for i in self.ids],self.originals)

    def test_dialogue_continues_across_visual_cuts_and_ducks_music(self):
        segments = [dict(self.segments[0], end_ms=750), dict(self.segments[1], end_ms=1000),
                    dict(self.segments[0], end_ms=1250)]
        cue = {"source_id": self.ids[1], "start_ms": 0, "end_ms": 1000, "output_start_ms": 250}
        audio = {"dialogue": [cue], "treatment":{"denoise":"off","normalize":True},
                 "ducking":{"depth_db":15,"attack_ms":10,"release_ms":10},
                 "background":{"music_id":self.track["id"],"gain_db":-6,"output_end_ms":3000}}
        edit = media.create_composition(self.project["id"],"Independent narration",segments,audio)
        self.assertEqual(edit["duration_ms"],3000)
        self.assertEqual(edit["audio_processing"]["segments"],[])
        self.assertEqual(len(edit["audio_processing"]["dialogue"]),1)
        self.assertEqual(edit["audio_processing"]["dialogue"][0]["speech_intervals"],[[0,1000]])
        for bad in ([dict(cue, output_start_ms=2500)], [cue,dict(cue,output_start_ms=500)],
                    [dict(cue,start_ms=2000,end_ms=3000)], [dict(cue,fade_in_ms=1000,fade_out_ms=1)]):
            with self.assertRaises(media.MediaError):
                media.create_composition(self.project["id"],"Invalid dialogue",segments,dict(audio,dialogue=bad))
        for mode in ("preview","export"):
            receipt=media.queue_rendition(edit["id"],mode)
            profile=receipt["profile"]
            self.assertEqual(profile["audio"]["processing"]["ducking"]["output_speech_intervals"],[[250,1250]])
            self.assertEqual(profile["audio"]["dialogue"][0]["output_start_sample"],12000)
            jobs.process_job.call_local(receipt["id"])
            job=Job.objects.get(pk=receipt["id"])
            self.assertEqual(job.state,Job.State.SUCCEEDED,job.error)
            samples=pcm(["-i",str(jobs.artifact_dir(job.id)/(mode+".mp4"))])
            self.assertGreater(frequency(samples,431,.5,.7),.10)
            self.assertGreater(frequency(samples,431,.85,1.15),.10)
            self.assertLess(frequency(samples,431,.05,.15),.008)
            self.assertLess(frequency(samples,431,1.5,1.65),.008)
            self.assertGreater(frequency(samples,997,1.5,1.65),frequency(samples,997,.5,.7)*4)
        self.assertEqual([media.source_path(i).read_bytes() for i in self.ids],self.originals)
        blank=media.create_composition(self.project["id"],"Silent video",segments,{"dialogue":[]})
        receipt=media.queue_rendition(blank["id"])
        jobs.process_job.call_local(receipt["id"])
        job=Job.objects.get(pk=receipt["id"])
        self.assertEqual(job.state,Job.State.SUCCEEDED,job.error)
        audio_stream=subprocess.check_output(["ffprobe","-v","error","-select_streams","a","-show_entries","stream=index","-of","csv=p=0",str(jobs.artifact_dir(job.id)/"preview.mp4")])
        self.assertFalse(audio_stream.strip())

    def test_ramp_render_reuses_frozen_evidence(self):
        segment = dict(self.segments[0], speed_ramp={"start":.5,"end":2,"steps":2},
                       freeze_ms=500, captions=[{"start_ms":0,"end_ms":1500,"text":"Ramp"}])
        audio = {"treatment":{"denoise":"off","normalize":True},"ducking":{"depth_db":12}}
        edit=media.create_composition(self.project["id"],"Ramp",[segment],audio)
        self.assertEqual(edit["duration_ms"],3000)
        self.assertEqual(len(edit["segments"]),1)
        for mode in ("preview","export"):
            receipt=media.queue_rendition(edit["id"],mode)
            profile=receipt["profile"]
            self.assertEqual(len(profile["timeline"]),2)
            self.assertEqual(profile["audio"]["output_samples"],144000)
            self.assertEqual(profile["audio"]["processing"]["ducking"]["output_speech_intervals"],[[0,2000]])
            jobs.process_job.call_local(receipt["id"])
            job=Job.objects.get(pk=receipt["id"])
            self.assertEqual(job.state,Job.State.SUCCEEDED,job.error)
            samples=pcm(["-i",str(jobs.artifact_dir(job.id)/(mode+".mp4"))])
            self.assertGreater(frequency(samples,431,.5,1.1),.035)
            self.assertLess(frequency(samples,431,2.6,2.9),.008)

    def test_dissolve_slide_and_independent_audio_fade(self):
        segments=[dict(self.segments[0],transition_out={"type":"dissolve","duration_ms":500}),
                  dict(self.segments[1],transition_out={"type":"slide_left","duration_ms":500},audio_fade_in_ms=500),
                  dict(self.segments[0],audio_fade_out_ms=500)]
        audio={"treatment":{"denoise":"off"},"ducking":{"depth_db":12}}
        edit=media.create_composition(self.project["id"],"Transitions",segments,audio)
        self.assertEqual(edit["duration_ms"],5000)
        for mode in ("preview","export"):
            receipt=media.queue_rendition(edit["id"],mode)
            p=receipt["profile"]
            self.assertEqual(p["output_frames"],p["fps"]*5)
            self.assertEqual(p["audio"]["output_samples"],240000)
            self.assertEqual(p["timeline"][1]["transition_in_frames"],p["fps"]//2)
            jobs.process_job.call_local(receipt["id"])
            job=Job.objects.get(pk=receipt["id"])
            self.assertEqual(job.state,Job.State.SUCCEEDED,job.error)
            samples=pcm(["-i",str(jobs.artifact_dir(job.id)/(mode+".mp4"))])
            self.assertAlmostEqual(len(samples)/48000,5,delta=.04)
            self.assertGreater(frequency(samples,431,2.1,2.4),.1)
