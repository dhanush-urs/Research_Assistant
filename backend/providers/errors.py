class ProviderError(Exception):
    """Base class for all provider-related errors."""
    pass

class AuthenticationError(ProviderError):
    """Raised when API keys are invalid or missing."""
    pass

class RateLimitError(ProviderError):
    """Raised when a provider's rate limit is exceeded."""
    pass

class TimeoutError(ProviderError):
    """Raised when a request to a provider times out."""
    pass

class InvalidRequestError(ProviderError):
    """Raised when the request parameters are invalid."""
    pass

class ModelUnavailableError(ProviderError):
    """Raised when the requested model is offline or unavailable."""
    pass

class StructuredOutputError(ProviderError):
    """Raised when the provider fails to return valid structured output (e.g. JSON schema mismatch)."""
    pass

class ProviderUnavailableError(ProviderError):
    """Raised when the provider's API is unreachable."""
    pass
