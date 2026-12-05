"""Per-request values that tools need but the model does not pass."""
from contextvars import ContextVar

# Telegram chat that a worker is serving. Triggers created by the agent notify this chat.
current_chat_id: ContextVar[int] = ContextVar("current_chat_id", default=0)
