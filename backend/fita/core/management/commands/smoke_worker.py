import time
from django.core.management.base import BaseCommand, CommandError
from fita.core.jobs import create_job, artifact_dir
from fita.core.models import Job

class Command(BaseCommand):
    help = "Validate the running Huey worker with a short silent synthetic video; creates a normal Job."
    def handle(self, *args, **kwargs):
        receipt=create_job()
        identifier=receipt["id"]
        self.stdout.write(f"Queued synthetic smoke job {identifier}")
        deadline=time.monotonic()+90
        while time.monotonic()<deadline:
            job=Job.objects.get(pk=identifier)
            if job.state==Job.State.SUCCEEDED:
                directory=artifact_dir(identifier)
                for name in ("preview.mp4","frame.png"):
                    if not (directory/name).is_file() or (directory/name).stat().st_size<1:
                        raise CommandError("Expected artifact missing")
                self.stdout.write(self.style.SUCCESS(f"PASS: job {identifier}, FFmpeg video and PNG generated"))
                return
            if job.state==Job.State.FAILED:
                raise CommandError(job.error)
            time.sleep(1)
        raise CommandError("Worker smoke timed out")
