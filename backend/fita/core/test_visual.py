import json
import subprocess
import tempfile
from pathlib import Path

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TransactionTestCase, override_settings

from . import editorial, visual, media, jobs
from .models import AssetAnalysis, Job, EditVersion


class VisualTests(SimpleTestCase):
    def test_styles_and_ratio(self):
        video=visual.validate({"aspect_ratio":"4:5","fit":"cover","caption_style":{"position":"top","color":"#123456"},
                               "overlays":[{"start_ms":250,"end_ms":750,"text":"One two","emphasis":[1],
                                            "style":{"animation":"fade","highlight_color":"#FF0000"}}]},1000)
        p={"width":180,"height":320,"fps":8,**editorial.plan([{"source_id":"a","start_ms":0,"end_ms":1000}],8)}
        visual.prepare(p,video)
        self.assertEqual((p["width"],p["height"]),(256,320))
        self.assertEqual(p["caption_timeline"][0]["output_start_frame"],2)
        ass=editorial.ass_text(p)
        self.assertIn("&H00563412",ass)
        self.assertIn("{\\c&H0000FF&}two",ass)
        self.assertIn("{\\fad(150,150)}",ass)
        for v in ({"aspect_ratio":"3:7"},{"aspect_ratio":[]},{"fit":"unknown"},
                  {"caption_style":{"color":"#nothex"}},{"overlays":[{"start_ms":0,"end_ms":1001,"text":"Long"}]},
                  {"overlays":[{"start_ms":0,"end_ms":10,"text":"{\\pos(1,1)}"}]},
                  {"overlays":[{"start_ms":0,"end_ms":10,"text":"A","emphasis":[1]}]}):
            with self.assertRaises(media.MediaError):
                visual.validate(v,1000)
        for v in ({"crop":{"x":.8,"y":0,"width":.4,"height":1}},{"focus":{"x":.5,"y":2}},
                  {"color":{"temperature":float("nan")}},{"color":{"monochrome":1}}):
            with self.assertRaises(media.MediaError):
                visual.segment_options(v)


class VisualRenderTests(TransactionTestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        settings=override_settings(DATA_DIR=self.root)
        settings.enable()
        self.addCleanup(settings.disable)
        collection=media.create_collection("Visual tests")
        self.project=media.create_project(collection["id"],"Visual")
        path=self.root/"red.mp4"
        subprocess.run(["ffmpeg","-v","error","-y","-f","lavfi","-i","color=red:s=160x90:r=8",
                        "-t","2","-c:v","libx264","-threads","1","-pix_fmt","yuv420p",str(path)],check=True,timeout=20)
        self.raw=path.read_bytes()
        self.source=media.import_source(self.project["id"],SimpleUploadedFile("red.mp4",self.raw))
        self.segment={"source_id":self.source["id"],"start_ms":0,"end_ms":2000}

    def test_focus_geometry_color_and_overlays(self):
        row=AssetAnalysis.objects.get(pk=self.source["analysis"]["id"])
        row.result={"intelligence":{"events":[{"type":"framing","id":"ev-1","peak_ms":500,"signals":{"center_x":.7,"center_y":.4}}]}}
        row.save(update_fields=["result"])
        Job.objects.filter(analysis=row).update(state=Job.State.SUCCEEDED)
        candidate=visual.suggest_focus(self.source["id"],0,2000)
        self.assertEqual(candidate["focus"],{"x":.7,"y":.4})
        self.assertEqual(visual.suggest_focus(self.source["id"],1000,2000)["state"],"center_fallback")
        segment={**self.segment,"focus":candidate["focus"],"crop":{"x":.1,"y":0,"width":.8,"height":1},
                 "color":{"temperature":.2,"contrast":1.1,"sharpness":.5,"exposure":.1,"monochrome":True},
                 "captions":[{"start_ms":500,"end_ms":1500,"text":"Test caption","emphasis":[1],"style":{"animation":"fade"}}]}
        video={"aspect_ratio":"16:9","fit":"cover","caption_style":{"size_pct":8,"color":"#FFFFFF"},
               "overlays":[{"start_ms":500,"end_ms":1000,"text":"Output title","style":{"position":"top"}}]}
        edit=media.create_composition(self.project["id"],"Visual edit",[segment],video=video)
        for mode,w,h in (("preview",320,180),("export",640,360)):
            receipt=media.queue_rendition(edit["id"],mode)
            p=receipt["profile"]
            self.assertEqual((p["width"],p["height"]),(w,h))
            jobs.process_job.call_local(receipt["id"])
            job=Job.objects.get(pk=receipt["id"])
            self.assertEqual(job.state,Job.State.SUCCEEDED,job.error)
            path=jobs.artifact_dir(job.id)/(mode+".mp4")
            info=json.loads(subprocess.check_output(["ffprobe","-v","error","-select_streams","v:0","-show_entries","stream=width,height","-of","json",str(path)]))
            self.assertEqual(info["streams"][0],{"width":w,"height":h})
            pixel=subprocess.check_output(["ffmpeg","-v","error","-i",str(path),"-frames:v","1","-vf","scale=1:1","-pix_fmt","rgb24","-threads","1","-f","rawvideo","-"])
            self.assertLess(max(pixel)-min(pixel),5)
        revision=media.revise_composition(edit["composition_id"],[self.segment])
        self.assertEqual(revision["video"],edit["video"])
        reset=media.revise_composition(edit["composition_id"],[self.segment],video={})
        self.assertEqual(reset["video"],{})
        self.assertEqual(EditVersion.objects.get(pk=edit["id"]).video,edit["video"])
        self.assertEqual(media.source_path(self.source["id"]).read_bytes(),self.raw)

    def test_integrated_visual_transitions_ramp_dialogue_overlays(self):
        blue=self.root/"blue.mp4"
        subprocess.run(["ffmpeg","-v","error","-y","-f","lavfi","-i","color=blue:s=160x90:r=8",
                        "-f","lavfi","-i","sine=frequency=431:sample_rate=48000",
                        "-t","2","-c:v","libx264","-threads","1","-pix_fmt","yuv420p","-c:a","aac",str(blue)],check=True,timeout=20)
        other=media.import_source(self.project["id"],SimpleUploadedFile("blue.mp4",blue.read_bytes()))
        segments=[{**self.segment,"transition_out":{"type":"dissolve","duration_ms":500}},
                  {"source_id":other["id"],"start_ms":0,"end_ms":2000},
                  {**self.segment,"speed_ramp":{"start":.5,"end":2,"steps":2},"color":{"monochrome":True}}]
        video={"aspect_ratio":"9:16","fit":"cover",
               "overlays":[{"start_ms":0,"end_ms":1000,"text":"First second","word_timings":[{"index":0,"start_ms":0,"end_ms":500},{"index":1,"start_ms":500,"end_ms":1000}]}]}
        audio={"dialogue":[{"source_id":other["id"],"start_ms":0,"end_ms":2000,"output_start_ms":1000}]}
        edit=media.create_composition(self.project["id"],"Integrated M9",segments,audio,video)
        self.assertEqual(edit["duration_ms"],6000)
        for mode in ("preview","export"):
            receipt=media.queue_rendition(edit["id"],mode)
            p=receipt["profile"]
            self.assertEqual(len(p["timeline"]),4)
            self.assertEqual([c["active_word_index"] for c in p["caption_timeline"]],[0,1])
            self.assertEqual(p["output_frames"],p["fps"]*6)
            jobs.process_job.call_local(receipt["id"])
            job=Job.objects.get(pk=receipt["id"])
            self.assertEqual(job.state,Job.State.SUCCEEDED,job.error)
            path=jobs.artifact_dir(job.id)/(mode+".mp4")
            pixel=subprocess.check_output(["ffmpeg","-v","error","-ss","1.75","-i",str(path),"-frames:v","1","-vf","scale=1:1","-pix_fmt","rgb24","-threads","1","-f","rawvideo","-"])
            self.assertGreater(pixel[0],50)
            self.assertGreater(pixel[2],50)
        self.assertEqual(media.source_path(self.source["id"]).read_bytes(),self.raw)
