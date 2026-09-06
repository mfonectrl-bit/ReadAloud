# -*- coding: utf-8 -*-
"""
tools/generate_session.py — Tạo Telethon StringSession cho News Voice Bot.

Chạy 1 lần TRÊN MÁY CÁ NHÂN (không chạy trên Railway để tránh session string
đi qua log server) bằng: `python tools/generate_session.py`

Cần chuẩn bị trước: TELEGRAM_API_ID + TELEGRAM_API_HASH (đăng ký tại
https://my.telegram.org), và số điện thoại tài khoản sẽ dùng để join voice
chat. Script sẽ hỏi mã OTP gửi qua Telegram (và mật khẩu 2FA nếu có bật).

⚠️ Session string in ra CÓ QUYỀN GẦN NHƯ TOÀN BỘ tài khoản — tuyệt đối
KHÔNG chia sẻ, không commit vào git, chỉ dán vào biến môi trường
TELEGRAM_SESSION trên Railway (Settings → Variables) rồi xoá khỏi màn hình.
"""
import asyncio
import getpass

from telethon import TelegramClient
from telethon.sessions import StringSession


async def main() -> None:
    print("=== Tạo Telethon StringSession cho News Voice Bot ===")
    api_id = int(input("TELEGRAM_API_ID: ").strip())
    api_hash = input("TELEGRAM_API_HASH: ").strip()

    async with TelegramClient(StringSession(), api_id, api_hash) as client:
        await client.start(
            phone=lambda: input("Số điện thoại (dạng +84...): ").strip(),
            password=lambda: getpass.getpass("Mật khẩu 2FA (Enter nếu không bật): "),
            code_callback=lambda: input("Mã OTP Telegram vừa gửi: ").strip(),
        )
        me = await client.get_me()
        session_str = client.session.save()

    print("\n=== ĐĂNG NHẬP THÀNH CÔNG ===")
    print(f"Tài khoản: {me.first_name} (@{me.username or 'không có username'})")
    print("\nDán chuỗi dưới đây vào biến môi trường TELEGRAM_SESSION trên Railway:")
    print("-" * 60)
    print(session_str)
    print("-" * 60)
    print("⚠️ KHÔNG chia sẻ chuỗi này cho bất kỳ ai — nó tương đương mật khẩu tài khoản.")


if __name__ == "__main__":
    asyncio.run(main())
