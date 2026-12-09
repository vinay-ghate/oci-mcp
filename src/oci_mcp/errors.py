"""Error types shared across the server."""

from mcp.server.mcpserver.exceptions import ToolError


class ToolFailure(ToolError):  # noqa: N818
    """A failure that is safe to show to the caller (no secrets, no stack trace)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


class AuthorizationError(ToolFailure):
    """The caller is authenticated but not allowed to do this."""

    def __init__(self, message: str) -> None:
        super().__init__("forbidden", message)


class AuthenticationError(Exception):
    """The API key is missing or invalid. `reason` is a short machine-readable label."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason
