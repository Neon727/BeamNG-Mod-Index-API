class BeamNGError(Exception):
    """Base exception for all BeamNG API errors."""
    pass

class BeamNGRateLimitError(BeamNGError):
    """Raised when the API rate limit is exceeded."""
    pass

class BeamNGNotFoundError(BeamNGError):
    """Raised when a mod is not found."""
    pass
