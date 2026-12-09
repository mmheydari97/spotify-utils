"""In-memory background jobs with named steps and progress, polled by the UI."""

import asyncio
import logging
import uuid
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager

from spotify_utils.models import Job, JobStatus, StepState, Step

MAX_JOBS = 200

log = logging.getLogger(__name__)


class JobRun:
    """Handle a job function uses to report its steps and progress."""

    def __init__(self, job: Job) -> None:
        self.job = job

    @asynccontextmanager
    async def step(self, index: int, detail: str = ""):
        step = self.job.steps[index]
        step.state = StepState.running
        if detail:
            step.detail = detail
        try:
            yield step
        except BaseException as e:
            step.state = StepState.error
            step.detail = str(e) or type(e).__name__
            raise
        if step.state == StepState.running:
            step.state = StepState.done

    def skip(self, index: int, detail: str = "") -> None:
        step = self.job.steps[index]
        step.state = StepState.skipped
        step.detail = detail

    def progress(self, done: int, total: int) -> None:
        self.job.progress.done = done
        self.job.progress.total = total


JobFn = Callable[[JobRun], Awaitable[dict]]


class JobManager:
    def __init__(self) -> None:
        self._jobs: OrderedDict[str, Job] = OrderedDict()
        self._tasks: set[asyncio.Task] = set()

    def get(self, job_id: str) -> Job | None:
        return self._jobs.get(job_id)

    def start(self, kind: str, step_labels: list[str], fn: JobFn) -> Job:
        job = Job(id=uuid.uuid4().hex, kind=kind, steps=[Step(label=s) for s in step_labels])
        self._jobs[job.id] = job
        while len(self._jobs) > MAX_JOBS:
            self._jobs.popitem(last=False)
        task = asyncio.create_task(self._run(job, fn))
        self._tasks.add(task)  # keep a reference so the task isn't garbage-collected
        task.add_done_callback(self._tasks.discard)
        return job

    async def _run(self, job: Job, fn: JobFn) -> None:
        job.status = JobStatus.running
        try:
            job.result = await fn(JobRun(job))
            job.status = JobStatus.done
        except Exception as e:
            log.exception("Job %s (%s) failed", job.id, job.kind)
            job.status = JobStatus.error
            job.error = str(e) or type(e).__name__

    async def shutdown(self) -> None:
        for task in list(self._tasks):
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
