class LeanuxError(Exception):
    """Base exception for Leanux."""


class ConfigurationError(LeanuxError):
    """Invalid or missing configuration."""


class ProviderError(LeanuxError):
    """Provider communication or response failure."""


class CommandValidationError(LeanuxError):
    """Invalid generated command."""
