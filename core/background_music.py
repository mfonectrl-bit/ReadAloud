# -*- coding: utf-8 -*-
"""
core/background_music.py — Danh sách nhạc nền/quảng cáo audio, phát NGẪU
NHIÊN khi hàng đợi tin hết (xem NewsEngine._play_background_music()). Có
tin mới về là ngắt NGAY, không đợi hết bài nhạc (xem
NewsEngine.handle_new_message()) — đúng yêu cầu Zosh xác nhận 2026-09-07.

Nguồn (cả 2, dùng chung 1 danh sách):
  1. File local trong thư mục config.BGMUSIC_DIR — kèm sẵn trong project,
     luôn có mỗi lần deploy vì nằm trong image, không mất khi restart.
  2. Link URL trong config.BGMUSIC_URLS — tải về cache cục bộ ĐÚNG 1 LẦN
     lúc khởi động, các lần phát sau dùng lại file cache, KHÔNG tải lại
     mỗi lần phát (tránh phụ thuộc mạng giữa lúc đang phát + tốn băng
     thông lặp lại vô ích).

Nếu KHÔNG cấu hình gì cả (thư mục rỗng/không tồn tại VÀ không có URL nào)
→ pick_random() luôn trả None → tính năng TỰ TẮT, hành vi y hệt trước khi
có tính năng này (im lặng chờ tin mới) — không phá gì của người không
dùng tính năng này.
"""
import hashlib
import os
import random
from typing import List, Optional

import requests

import config
from logger import get_logger

log = get_logger("background_music")

_AUDIO_EXTS = (".mp3", ".wav", ".ogg", ".m4a", ".aac", ".flac", ".opus")
_CACHE_DIR = "/tmp/bgmusic_cache"
_DOWNLOAD_TIMEOUT = 30   # giây — nhạc/quảng cáo thường vài MB, không cần lâu hơn


class BackgroundMusicLibrary:
    def __init__(self):
        self._tracks: List[str] = []
        self._load_local_files()
        self._download_urls()
        if self._tracks:
            log.info(f"[BackgroundMusic] Sẵn sàng {len(self._tracks)} bài nhạc nền/quảng cáo.")
        else:
            log.info("[BackgroundMusic] Không có nguồn nhạc nào được cấu hình — tính năng tắt "
                      "(BGMUSIC_DIR rỗng/không có file, BGMUSIC_URLS rỗng).")

    def _load_local_files(self) -> None:
        d = config.BGMUSIC_DIR
        if not d or not os.path.isdir(d):
            return
        for name in sorted(os.listdir(d)):
            if name.lower().endswith(_AUDIO_EXTS):
                self._tracks.append(os.path.join(d, name))

    def _download_urls(self) -> None:
        if not config.BGMUSIC_URLS:
            return
        os.makedirs(_CACHE_DIR, exist_ok=True)
        for url in config.BGMUSIC_URLS:
            ext = os.path.splitext(url.split("?")[0])[1].lower()
            if ext not in _AUDIO_EXTS:
                ext = ".mp3"   # mặc định — hầu hết link quảng cáo/nhạc là mp3
            fname = hashlib.sha1(url.encode()).hexdigest()[:16] + ext
            path = os.path.join(_CACHE_DIR, fname)
            if os.path.exists(path):
                self._tracks.append(path)
                continue
            try:
                resp = requests.get(url, timeout=_DOWNLOAD_TIMEOUT)
                resp.raise_for_status()
                with open(path, "wb") as f:
                    f.write(resp.content)
                self._tracks.append(path)
                log.info(f"[BackgroundMusic] Đã tải về cache: {url}")
            except Exception as e:
                log.warning(f"[BackgroundMusic] Không tải được '{url}', bỏ qua nguồn này: {e}")

    def pick_random(self) -> Optional[str]:
        """Trả về path 1 file audio ngẫu nhiên, hoặc None nếu không có
        nguồn nào (tính năng tắt)."""
        if not self._tracks:
            return None
        return random.choice(self._tracks)
