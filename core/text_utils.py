# -*- coding: utf-8 -*-
"""core/text_utils.py — Làm sạch HTML từ RSS `desc` và chia đoạn văn bản dài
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


def build_reading_text(title: str, desc: str, source: str = "") -> str:
    """Ghép tiêu đề + nội dung thành 1 đoạn văn để đọc — đọc NGUYÊN VĂN từ
    RSS, KHÔNG tóm tắt (quyết định của Zosh, xem PROJECT_STATE.md)."""
    body = strip_html(desc)
    parts = [title.strip()]
    if source:
        parts.append(f"Nguồn: {source}.")
    if body:
        parts.append(body)
    return "\n".join(p for p in parts if p)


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
        # Ưu tiên cắt ở dấu câu kết thúc câu, rồi mới đến khoảng trắng.
        cut = max(window.rfind(". "), window.rfind("! "), window.rfind("? "),
                   window.rfind("\n"))
        if cut < max_chars * 0.5:   # không tìm được điểm cắt hợp lý -> cắt cứng ở khoảng trắng
            cut = window.rfind(" ")
        if cut <= 0:
            cut = max_chars   # không có khoảng trắng nào (hiếm) -> cắt cứng
        chunks.append(remaining[:cut + 1].strip())
        remaining = remaining[cut + 1:].strip()
    if remaining:
        chunks.append(remaining)
    return chunks
