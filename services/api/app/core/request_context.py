from contextvars import ContextVar


session_token: ContextVar[str | None] = ContextVar("session_token", default=None)
