"""Data models shared by the core, the API, the CLI and the UI."""

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class Track(BaseModel):
    uri: str
    name: str = ""
    artists: str = ""
    duration_ms: int | None = None


class Playlist(BaseModel):
    """Same JSON shape the original scripts read and wrote."""

    name: str | None = None
    description: str = ""
    tracks: list[Track] = Field(default_factory=list)
    # Where the tracks came from: "api" (complete) or "embed" (may be capped near 100).
    source: str | None = None


class StepState(StrEnum):
    pending = "pending"
    running = "running"
    done = "done"
    error = "error"
    skipped = "skipped"


class Step(BaseModel):
    label: str
    state: StepState = StepState.pending
    detail: str = ""


class JobStatus(StrEnum):
    pending = "pending"
    running = "running"
    done = "done"
    error = "error"


class Progress(BaseModel):
    done: int = 0
    total: int = 0


class Job(BaseModel):
    id: str
    kind: str
    status: JobStatus = JobStatus.pending
    steps: list[Step] = Field(default_factory=list)
    progress: Progress = Field(default_factory=Progress)
    result: dict[str, Any] | None = None
    error: str | None = None
