"""Exceptions raised by the API layer. Callers never see raw HTTP errors."""


class ApiError(Exception):
    """Base class for every error raised by the API layer."""


class AuthenticationError(ApiError):
    """The login was rejected (bad email, password or admin code)."""


class SessionExpiredError(ApiError):
    """The server no longer recognises our session."""


class ServerError(ApiError):
    """The server answered with an unexpected status or body."""

    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


class DownloadError(ApiError):
    """A file could not be downloaded."""


class ConnectionFailedError(ApiError):
    """The server could not be reached (no internet, DNS, timeout, connection dropped). Trying again later may work."""
