from enum import Enum


class ErrorCode(str, Enum):
    FORBIDDEN = "forbidden"
    NOT_FOUND = "not_found"
    INVALID_REQUEST = "invalid_request"
    NEEDS_CLARIFICATION = "needs_clarification"


class ToolError(Exception):
    """Domain error mapped cleanly to the required {ok: false, error: {...}} envelope."""

    def __init__(self, code: ErrorCode, message: str):
        super().__init__(message)
        self.code = code
        self.message = message

    def to_response(self) -> dict:
        return {
            "ok": False,
            "error": {
                "code": self.code.value,
                "message": self.message,
            },
        }