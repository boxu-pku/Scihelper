"""Domain errors shared by the repository and HTTP boundary."""


class ResearchAppError(Exception):
    """Base class for expected domain failures."""


class NotFound(ResearchAppError):
    """A requested entity does not exist or was soft-deleted."""


class Conflict(ResearchAppError):
    """Optimistic concurrency or uniqueness conflict."""

    def __init__(self, code: str, message: str | None = None):
        super().__init__(message or code)
        self.code = code


class ValidationFailure(ResearchAppError):
    """Input is structurally valid JSON but invalid for the domain."""


class JobCancelled(ResearchAppError):
    """A durable job was cancelled before its domain result was committed."""
