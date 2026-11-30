"""Lưu lịch sử hội thoại tạm thời trong RAM."""

from __future__ import annotations

import re
import time
from collections import OrderedDict, deque
from copy import deepcopy
from dataclasses import asdict, dataclass
from threading import RLock
from typing import Callable, Literal


Role = Literal["user", "assistant"]

CONVERSATION_ID_PATTERN = re.compile(
    r"^[a-zA-Z0-9._:-]{1,128}$"
)


@dataclass(frozen=True)
class ConversationTurn:
    role: Role
    content: str
    status: str | None = None


@dataclass
class ConversationState:
    turns: deque[ConversationTurn]
    updated_at: float


class ConversationStore:
    """Quản lý nhiều cuộc hội thoại trong RAM."""

    def __init__(
        self,
        *,
        ttl_seconds: float = 7200,
        max_conversations: int = 1000,
        max_turns: int = 10,
        max_content_chars: int = 4000,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if ttl_seconds <= 0:
            raise ValueError("ttl_seconds phải lớn hơn 0")

        if max_conversations <= 0:
            raise ValueError(
                "max_conversations phải lớn hơn 0"
            )

        if max_turns <= 0:
            raise ValueError("max_turns phải lớn hơn 0")

        if max_content_chars <= 0:
            raise ValueError(
                "max_content_chars phải lớn hơn 0"
            )

        self.ttl_seconds = ttl_seconds
        self.max_conversations = max_conversations
        self.max_turns = max_turns
        self.max_content_chars = max_content_chars
        self._clock = clock

        self._conversations: OrderedDict[
            str,
            ConversationState,
        ] = OrderedDict()

        self._lock = RLock()

    def _validate_conversation_id(
        self,
        conversation_id: str,
    ) -> str:
        if not isinstance(conversation_id, str):
            raise ValueError(
                "conversation_id phải là chuỗi"
            )

        value = conversation_id.strip()

        if not CONVERSATION_ID_PATTERN.fullmatch(value):
            raise ValueError(
                "conversation_id không hợp lệ"
            )

        return value

    def _cleanup_expired(self, now: float) -> None:
        expired_ids = [
            conversation_id
            for conversation_id, state
            in self._conversations.items()
            if now - state.updated_at >= self.ttl_seconds
        ]

        for conversation_id in expired_ids:
            self._conversations.pop(
                conversation_id,
                None,
            )

    def append(
        self,
        conversation_id: str,
        *,
        role: Role,
        content: str,
        status: str | None = None,
    ) -> None:
        conversation_id = (
            self._validate_conversation_id(
                conversation_id
            )
        )

        if role not in {"user", "assistant"}:
            raise ValueError(
                "role phải là user hoặc assistant"
            )

        if not isinstance(content, str):
            raise ValueError("content phải là chuỗi")

        content = content.strip()

        if not content:
            raise ValueError(
                "content không được rỗng"
            )

        content = content[:self.max_content_chars]
        now = self._clock()

        turn = ConversationTurn(
            role=role,
            content=content,
            status=status,
        )

        with self._lock:
            self._cleanup_expired(now)

            state = self._conversations.get(
                conversation_id
            )

            if state is None:
                if (
                    len(self._conversations)
                    >= self.max_conversations
                ):
                    self._conversations.popitem(
                        last=False
                    )

                state = ConversationState(
                    turns=deque(
                        maxlen=self.max_turns
                    ),
                    updated_at=now,
                )

                self._conversations[
                    conversation_id
                ] = state

            state.turns.append(turn)
            state.updated_at = now

            # Đưa hội thoại vừa sử dụng xuống cuối
            # để hỗ trợ loại bỏ theo LRU.
            self._conversations.move_to_end(
                conversation_id
            )

    def get_history(
        self,
        conversation_id: str,
    ) -> list[dict[str, str | None]]:
        conversation_id = (
            self._validate_conversation_id(
                conversation_id
            )
        )

        now = self._clock()

        with self._lock:
            self._cleanup_expired(now)

            state = self._conversations.get(
                conversation_id
            )

            if state is None:
                return []

            state.updated_at = now

            self._conversations.move_to_end(
                conversation_id
            )

            history = [
                asdict(turn)
                for turn in state.turns
            ]

            return deepcopy(history)

    def clear(
        self,
        conversation_id: str,
    ) -> bool:
        conversation_id = (
            self._validate_conversation_id(
                conversation_id
            )
        )

        with self._lock:
            return (
                self._conversations.pop(
                    conversation_id,
                    None,
                )
                is not None
            )

    def clear_all(self) -> None:
        with self._lock:
            self._conversations.clear()

    def count(self) -> int:
        now = self._clock()

        with self._lock:
            self._cleanup_expired(now)
            return len(self._conversations)


conversation_store = ConversationStore()