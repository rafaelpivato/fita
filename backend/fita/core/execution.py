"""Cancellable subprocesses scoped to a durable job attempt.

No user-supplied commands. Polling uses bounded temporary files instead of pipes,
so long-running FFmpeg/Whisper subprocesses cannot deadlock on output. Only the
current attempt may write progress or terminal state.
"""
import contextvars
import os
import signal
import subprocess
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from django.utils import timezone

from .models import Job

_attempt = contextvars.ContextVar("fita_job_attempt", default=None)


class Cancelled(Exception):
    pass


@contextmanager
def attempt(identifier, token):
    old = _attempt.set((identifier, token))
    try:
        yield
    finally:
        _attempt.reset(old)


def checkpoint(stage=None, progress=None):
    active = _attempt.get()
    if not active:
        return
    identifier, token = active
    row = Job.objects.filter(pk=identifier, run_token=token, state=Job.State.RUNNING).values(
        "cancel_requested", "progress").first()
    if not row or row["cancel_requested"]:
        raise Cancelled()
    now = timezone.now()
    values = {"heartbeat_at": now, "updated_at": now}
    if stage is not None:
        values["stage"] = stage
    if progress is not None:
        values["progress"] = max(row["progress"], min(99, max(0, int(progress))))
    updated = Job.objects.filter(pk=identifier, run_token=token, state=Job.State.RUNNING,
                                 cancel_requested=False).update(**values)
    if not updated:
        raise Cancelled()


def _stop(proc):
    if proc.poll() is not None:
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
        proc.wait(timeout=3)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
        proc.wait(timeout=3)
    except ProcessLookupError:
        proc.wait()


def run(args, *, timeout, check=True, capture_output=False, stdout=None, stderr=None,
        cwd=None, progress=None):
    """Like the used subset of subprocess.run; progress=(stage, start, end, seconds)."""
    if not _attempt.get():
        return subprocess.run(args, timeout=timeout, check=check, capture_output=capture_output,
                              stdout=stdout, stderr=stderr, cwd=cwd)
    with tempfile.TemporaryDirectory(prefix="fita-exec-") as directory:
        progress_path = Path(directory) / "progress"
        command = list(args)
        if progress:
            stage, start, end, duration = progress
            checkpoint(stage, start)
            if command[0] == "ffmpeg" and duration:
                command[1:1] = ["-progress", str(progress_path), "-nostats"]
        else:
            checkpoint()
        with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
            proc = subprocess.Popen(command, stdin=subprocess.DEVNULL,
                                    stdout=out if capture_output or stdout == subprocess.PIPE else subprocess.DEVNULL,
                                    stderr=err if capture_output or stderr == subprocess.PIPE else subprocess.DEVNULL,
                                    cwd=cwd, start_new_session=True)
            deadline = time.monotonic() + timeout
            last = 0.0
            try:
                while proc.poll() is None:
                    now = time.monotonic()
                    if now >= deadline:
                        raise subprocess.TimeoutExpired(args, timeout)
                    if now - last >= 1:
                        fraction = None
                        if progress and duration and progress_path.is_file():
                            # Read the tail only, regardless of media duration.
                            with progress_path.open("rb") as f:
                                f.seek(max(0, f.seek(0, 2) - 4096))
                                lines = f.read().decode(errors="replace").splitlines()
                            for line in reversed(lines):
                                if line.startswith("out_time_us="):
                                    try:
                                        fraction = min(1, max(0, int(line.split("=",1)[1]) / 1e6 / duration))
                                    except ValueError:
                                        pass
                                    break
                        checkpoint(stage if progress else None, start+(end-start)*fraction if fraction is not None else None)
                        last = now
                    time.sleep(.2)
                checkpoint(progress[0] if progress else None, progress[2] if progress and proc.returncode==0 else None)
            except BaseException:
                _stop(proc)
                raise
            out.seek(0); err.seek(0)
            output = out.read() if capture_output or stdout == subprocess.PIPE else None
            errors = err.read() if capture_output or stderr == subprocess.PIPE else None
            if check and proc.returncode:
                raise subprocess.CalledProcessError(proc.returncode, args, output=output, stderr=errors)
            return subprocess.CompletedProcess(args, proc.returncode, output, errors)
