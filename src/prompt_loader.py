"""Tải và render prompt UTF-8 từ thư mục prompts."""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path
from string import Template


ROOT = Path(__file__).resolve().parents[1]
PROMPT_DIR = ROOT / "prompts"
PROMPT_NAME = re.compile(r"^[a-z][a-z0-9_]*\.txt$")


@lru_cache(maxsize=16)
def load_prompt(filename: str) -> str:
    """Đọc một prompt được phép và cache nội dung trong tiến trình."""
    if not isinstance(filename, str) or not PROMPT_NAME.fullmatch(filename):
        raise ValueError("Tên prompt không hợp lệ")

    path = PROMPT_DIR / filename
    if not path.is_file():
        raise FileNotFoundError(f"Không tìm thấy prompt: {path}")

    content = path.read_text(encoding="utf-8").strip()
    if not content:
        raise ValueError(f"Prompt rỗng: {path}")
    return content


def render_prompt(filename: str, **values: str) -> str:
    """Thay các biến $name trong prompt; báo lỗi nếu thiếu biến."""
    return Template(load_prompt(filename)).substitute(values)

