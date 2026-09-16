# -*- coding: utf-8 -*-
"""core/text_utils.py — Làm sạch nội dung tin nhắn và chia đoạn văn bản dài
trước khi đưa vào TTS (Gemini TTS giới hạn ký tự/lần gọi)."""
import html
import re

_TAG_RE      = re.compile(r"<[^>]+>")
_MULTI_WS_RE = re.compile(r"[ \t]+")
_MULTI_NL_RE = re.compile(r"\n{3,}")


def strip_html(raw: str) -> str:
    """Bỏ hết thẻ HTML, giữ lại xuống dòng hợp lý cho <br>/<p>, unescape entity."""
    if not raw:
        return ""
    text = raw.replace("<br>", "\n").replace("<br/>", "\n").replace("<br />", "\n")
    text = re.sub(r"</p\s*>", "\n\n", text, flags=re.I)
    text = _TAG_RE.sub("", text)
    text = html.unescape(text)
    text = _MULTI_WS_RE.sub(" ", text)
    text = _MULTI_NL_RE.sub("\n\n", text)
    return text.strip()


def build_reading_text(text: str) -> str:
    """Chuẩn hoá nội dung tin nhắn Telegram để đọc — đọc NGUYÊN VĂN, KHÔNG
    tóm tắt (giữ nguyên quyết định cũ). strip_html để phòng trường hợp text
    dán vào có lẫn thẻ HTML/entity, vô hại nếu text đã sạch sẵn."""
    return strip_html(text or "").strip()


def chunk_text(text: str, max_chars: int) -> list:
    """Chia văn bản dài thành các đoạn <= max_chars, cắt ở ranh giới câu/
    khoảng trắng gần nhất để không cắt ngang từ, tránh Gemini TTS phát âm
    dở dang giữa câu ở lượt kế."""
    text = text.strip()
    if len(text) <= max_chars:
        return [text] if text else []

    chunks = []
    remaining = text
    while len(remaining) > max_chars:
        window = remaining[:max_chars]
        # [v0.9.14] Cắt ở dấu câu / xuống dòng / khoảng trắng (chunk ngắn ~500).
        candidates = [
            window.rfind(". "), window.rfind("! "), window.rfind("? "),
            window.rfind(".\n"), window.rfind("!\n"), window.rfind("?\n"),
            window.rfind("\n"), window.rfind("; "), window.rfind(": "),
        ]
        cut = max(candidates)
        if cut < max_chars * 0.4:
            cut = window.rfind(" ")
        if cut <= 0:
            cut = max_chars
        chunks.append(remaining[: cut + 1].strip())
        remaining = remaining[cut + 1 :].strip()
    if remaining:
        chunks.append(remaining)
    return chunks
