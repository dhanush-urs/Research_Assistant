from typing import Optional


class ProviderError(Exception):
    """Base class for all provider-related errors."""

    def __init__(
        self,
        message: str,
        *,
        status_code: Optional[int] = None,
        retry_after: Optional[float] = None,
        provider: Optional[str] = None,
    ):
        super().__init__(message)
        self.status_code = status_code
        self.retry_after = retry_after
        self.provider = provider


class AuthenticationError(ProviderError):
    """Raised when API keys are invalid, forbidden, or missing (401/403)."""
    pass


class RateLimitError(ProviderError):
    """Raised when a provider's rate limit or quota is exceeded (429)."""
    pass


class TimeoutError(ProviderError):
    """Raised when a request to a provider times out."""
    pass


class InvalidRequestError(ProviderError):
    """Raised when the request parameters are invalid (400/422)."""
    pass


class ModelUnavailableError(ProviderError):
    """Raised when the requested model is offline, EOL, or not found (404/410)."""
    pass


class StructuredOutputError(ProviderError):
    """Raised when the provider fails to return valid structured output."""
    pass


class ProviderUnavailableError(ProviderError):
    """Raised when the provider's API is unreachable or overloaded (502/503/504)."""
    pass
