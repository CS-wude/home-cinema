"""Stable transport errors, shared by versioned clients."""

from pydantic import BaseModel


class ApiError(BaseModel):
    code: str
    message: str
    retryable: bool


class ErrorEnvelope(BaseModel):
    error: ApiError
