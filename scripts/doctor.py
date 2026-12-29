#!/usr/bin/env python3
"""检查本机是否具备读取额度的条件。不打印 token、cookie 或账号。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import local_os  # noqa: E402
import sources  # noqa: E402


def mark(ok: bool) -> str:
    return "就绪" if ok else "未找到"


def main() -> int:
    print("本项目主要提供前端和思路。请本地 AI 先按当前电脑自测功能是否正常。")
    print(f"系统: {sys.platform}")
    print("本机来源:")
    for item in sources.probe_local_sources():
        print(f"  {item['name']}: {mark(item['found'])}")
    print("供应商凭证来源:")
    for group_id, label in sources.secret_source_summary().items():
        print(f"  {group_id}: {label}")
    print(f"Codex 登录文件: {mark(local_os.codex_auth_path().exists())}")
    print(f"Cursor 状态库: {mark(local_os.cursor_state_db().exists())}")
    print(f"Codex 命令: {mark(bool(local_os.find_codex_bin()))}")
    servers = local_os.list_antigravity_processes()
    print(f"Antigravity 本机服务: {'运行中' if servers else '未打开'}")
    chrome_roots = [root for _account, _service, root in local_os.chrome_cookie_roots() if root.exists()]
    print(f"可读取的 Chromium 配置目录: {len(chrome_roots)}")
    print("下一步: 启动面板后打开 /api/doctor，逐项核对各供应商是否 available。")
    print("失败时只记录现象，不要打印凭证。读不到时按本机实际软件或登录方式补读取。")
    if local_os.IS_WINDOWS:
        print("Windows 说明: 先打开对应 AI 客户端并登录。Muse 需要本机 Chrome/Edge 已登录 muse.ai。")
    elif local_os.IS_MAC:
        print("macOS 说明: Muse 需要允许读取浏览器数据；Antigravity 需要先打开。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
