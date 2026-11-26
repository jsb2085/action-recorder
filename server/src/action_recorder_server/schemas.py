from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class RecordingInsightOut(BaseModel):
    id: str
    text: str


class RecordingOut(BaseModel):
    id: str
    title: str | None = None
    status: Literal["processing", "ready", "failed"]
    created_at: str
    duration_seconds: float | None = None
    transcript: str | None = None
    summary: str | None = None
    error: str | None = None
    takeaways: list[RecordingInsightOut] = Field(default_factory=list)
    tasks: list[RecordingInsightOut] = Field(default_factory=list)


class DigestInsightOut(BaseModel):
    id: str
    text: str
    recording_id: str
    recording_title: str | None = None


class InsightDayOut(BaseModel):
    date: str
    takeaways: list[DigestInsightOut] = Field(default_factory=list)
    tasks: list[DigestInsightOut] = Field(default_factory=list)


class InsightsDigestOut(BaseModel):
    days: int
    timezone: str
    entries: list[InsightDayOut] = Field(default_factory=list)


class ThreadOut(BaseModel):
    id: str
    title: str | None = None
    created_at: str
    updated_at: str
    recording_id: str | None = None


class ThreadCreate(BaseModel):
    title: str | None = None
    recording_id: str | None = None


class MessageOut(BaseModel):
    id: str
    thread_id: str
    role: str
    content: str
    created_at: str


class ThreadDetailOut(ThreadOut):
    messages: list[MessageOut] = Field(default_factory=list)


class ChatRequest(BaseModel):
    thread_id: str | None = None
    message: str = Field(min_length=1)
