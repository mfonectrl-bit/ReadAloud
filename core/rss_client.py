# -*- coding: utf-8 -*-
"""
core/rss_client.py — Client HTTP gọi vào RSS Feed Reader app (server KHÁC,
độc lập hoàn toàn). Chỉ dùng requests + header X-API-Key, không import bất
kỳ module nào của project RSS.

Endpoints dùng (đã xác nhận có sẵn trong proxy.py của RSS app, KHÔNG cần
sửa gì bên đó):
    GET /api/feeds
        -> {"feeds": [...], "tg_channels": [...], ...}
    GET /fetch?url=<feed_url>&translate=1&history_limit=20
        -> {"items": [{"guid","title","link","pubDate","desc","translated","category"}, ...]}
"""
import asyncio
import functools
from typing import Optional

import requests

from config import RSS_API_BASE_URL, RSS_API_KEY, RSS_FETCH_TIMEOUT_SEC
from logger import get_logger

log = get_logger("rss_client")


class RssClientError(Exception):
    pass


class RssClient:
    def __init__(self, base_url: str = "", api_key: str = ""):
        self.base_url = (base_url or RSS_API_BASE_URL).rstrip("/")
        self.api_key = api_key or RSS_API_KEY
        if not self.base_url:
            raise RssClientError(
                "RSS_API_BASE_URL chưa cấu hình — set trong biến môi trường "
                "(vd https://your-rss-app.onrender.com)."
            )
        self._session = requests.Session()
        self._session.headers.update({"X-API-Key": self.api_key})

    # --- sync core, wrap async bên ngoài để không block event loop ---
    def _get_sync(self, path: str, params: Optional[dict] = None) -> dict:
        url = f"{self.base_url}{path}"
        try:
            resp = self._session.get(url, params=params, timeout=RSS_FETCH_TIMEOUT_SEC)
        except requests.RequestException as e:
            raise RssClientError(f"Không gọi được RSS app ({url}): {e}") from e
        if resp.status_code == 401:
            raise RssClientError(
                "RSS app trả 401 Unauthorized — kiểm tra lại RSS_API_KEY có "
                "khớp APP_API_KEY bên RSS app không."
            )
        if resp.status_code >= 400:
            raise RssClientError(f"RSS app trả lỗi {resp.status_code}: {resp.text[:300]}")
        try:
            return resp.json()
        except ValueError as e:
            raise RssClientError(f"RSS app trả về không phải JSON hợp lệ: {e}") from e

    async def _get(self, path: str, params: Optional[dict] = None) -> dict:
        loop = asyncio.get_running_loop()
        fn = functools.partial(self._get_sync, path, params)
        return await loop.run_in_executor(None, fn)

    async def list_feeds(self) -> list:
        """Trả về danh sách feed đang theo dõi bên RSS app (để hiện cho admin
        chọn lúc /attach), KHÔNG bắt buộc dùng — admin có thể tự nhập thẳng
        URL feed nếu muốn theo dõi 1 nguồn không có trong danh sách chung."""
        data = await self._get("/api/feeds")
        return data.get("feeds", [])

    async def fetch_items(self, feed_url: str, history_limit: int = 20,
                           translate: bool = True, category: str = "") -> list:
        """Lấy danh sách bài mới nhất của 1 feed, đã dịch sẵn (nếu RSS app
        bật translate). Mỗi item: {guid, title, link, pubDate, desc,
        translated, category}."""
        params = {
            "url": feed_url,
            "translate": "1" if translate else "0",
            "history_limit": str(history_limit),
        }
        if category:
            params["category"] = category
        data = await self._get("/fetch", params=params)
        return data.get("items", [])
