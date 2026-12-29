#!/usr/bin/env python3
"""检查本机是否具备读取额度的条件。不打印 token、cookie 或账号。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import local_os  # noqa: E402


def mark(ok: bool) -> str:
    return "就绪" if ok else "未找到"


def main() -> int:
    print(f"系统: {sys.platform}")
    print(f"CC Switch 数据库: {mark(local_os.cc_switch_db().exists())}")
    print(f"Codex 登录文件: {mark(local_os.codex_auth_path().exists())}")
    print(f"Cursor 状态库: {mark(local_os.cursor_state_db().exists())}")
    print(f"Codex 命令: {mark(bool(local_os.find_codex_bin()))}")
    servers = local_os.list_antigravity_processes()
    print(f"Antigravity 本机服务: {'运行中' if servers else '未打开'}")
    chrome_roots = [root for _account, _service, root in local_os.chrome_cookie_roots() if root.exists()]
    print(f"可读取的 Chromium 配置目录: {len(chrome_roots)}")
    if local_os.IS_WINDOWS:
        print("Windows 说明: 先打开对应 AI 客户端并登录。Muse 需要本机 Chrome/Edge 已登录 muse.ai。")
    elif local_os.IS_MAC:
        print("macOS 说明: Muse 需要允许读取浏览器数据；Antigravity 需要先打开。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
