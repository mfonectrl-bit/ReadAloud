# -*- coding: utf-8 -*-
"""logger.py — Logging setup riêng cho News Voice Bot (độc lập, không dùng
chung logger config với AI Voice Chat hay RSS app)."""
import logging
import sys

from config import LOG_LEVEL


# [log-filter] Chặn ĐÚNG 1 loại noise vô hại đã xác nhận với bro:
# "Exception ignored in: <coroutine object Connection._recv_loop ...>"
# kèm "RuntimeError: coroutine ignored GeneratorExit" — do Python 3.12
# siết chặt xử lý GeneratorExit trên coroutine _recv_loop của Telethon
# lúc container/kết nối TCP bị đóng (restart/deploy/mất kết nối), KHÔNG
# ảnh hưởng chức năng đọc tin/phát nhạc/đăng bài. Đây là "unraisable
# exception" (in thẳng ra stderr qua sys.unraisablehook, không qua
# logging module) nên phải chặn ở đây, không chặn được bằng logging
# Filter thông thường. Mọi lỗi unraisable KHÁC vẫn in ra bình thường
# qua hook mặc định — chỉ lọc đúng chữ ký lỗi này, không giấu lỗi thật.
_default_unraisablehook = sys.unraisablehook


def _filtered_unraisablehook(unraisable) -> None:
    obj_repr = repr(getattr(unraisable, "object", ""))
    exc_type_name = getattr(unraisable.exc_type, "__name__", "")
    if "Connection._recv_loop" in obj_repr and exc_type_name == "RuntimeError":
        return
    _default_unraisablehook(unraisable)


sys.unraisablehook = _filtered_unraisablehook


def get_logger(name: str) -> logging.Logger:
    logger = logging.getLogger(name)
    if not logger.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(logging.Formatter(
            "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
            datefmt="%Y-%m-%dT%H:%M:%S",
        ))
        logger.addHandler(handler)
        logger.setLevel(getattr(logging, LOG_LEVEL.upper(), logging.INFO))
        logger.propagate = False
    return logger
