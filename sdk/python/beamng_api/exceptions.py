import time
from email.utils import parsedate_to_datetime
from typing import Optional


class BeamNGError(Exception):
    """Base exception for all BeamNG API errors."""
    pass


class BeamNGRateLimitError(BeamNGError):
    """Raised when the API rate limit is exceeded."""

    def __init__(self, message: str = "Rate limit exceeded.", retry_after_seconds: float = 1.0):
        super().__init__(message)
        self.retry_after_seconds = retry_after_seconds


class BeamNGNotFoundError(BeamNGError):
    """Raised when a mod is not found."""
    pass


def parse_retry_after(header: Optional[str], default: float = 1.0) -> float:
    """Parse a Retry-After header (delta-seconds or HTTP-date) into seconds."""
    if not header:
        return default
    header = header.strip()
    try:
        return max(0.0, float(header))
    except ValueError:
        pass
    try:
        return max(0.0, parsedate_to_datetime(header).timestamp() - time.time())
    except Exception:
        return default
