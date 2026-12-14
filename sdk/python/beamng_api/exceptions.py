class BeamNGError(Exception):
    """Base exception for all BeamNG API errors."""
    pass

class BeamNGRateLimitError(BeamNGError):
    """Raised when the API rate limit is exceeded."""
    def __init__(self, message: str, retry_after_seconds: float = 1.0):
        super().__init__(message)
        self.retry_after_seconds = retry_after_seconds

class BeamNGNotFoundError(BeamNGError):
    """Raised when a mod is not found."""
    pass
