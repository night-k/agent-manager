#!/usr/bin/env python3
"""本机供应商用量面板。读取当前电脑上的登录，运行时查询套餐剩余额度。"""

from __future__ import annotations

import base64
import errno
import gzip
import hashlib
import hmac
import json
import math
import os
import re
import shutil
import socket
import sqlite3
import ssl
import struct
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
import webbrowser

import local_os
import sources
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent
WEB = ROOT / "web"
DATA = ROOT / "data"
SNAPSHOT_PATH = DATA / "quota-snapshots.json"
CONFIG_PATH = ROOT / "config.json"
DB_PATH = local_os.cc_switch_db()
HOST = "127.0.0.1"
PORT = 18765
QUOTA_TTL_SEC = 45
SNAPSHOT_KEEP = 800
MIN_FIVE_DROP = 3.0
CONFIG_BODY_LIMIT = 20000

# 用户要求：OpenClaw 暂不统计
EXCLUDED_APP_TYPES = {"openclaw"}
EXCLUDED_PROVIDER_IDS = {
    "zai",
    "zhipu-glm-openclaw",
    "kimi",
    "minimax",
    "deepseek",
}

PROVIDER_GROUPS = [
    {
        "id": "cursor",
        "name": "Cursor",
        "match_ids": {"cursor-desktop"},
        "quota": "cursor",
    },
    {
        "id": "glm",
        "name": "智谱 GLM",
        "match_ids": {"zhipu-glm-claude", "zhipu-glm-claude-desktop"},
        "quota": "glm",
    },
    {
        "id": "kimi",
        "name": "Kimi",
        "match_ids": {"kimi-code", "kimi-code-desktop"},
        "quota": "kimi",
    },
    {
        "id": "minimax",
        "name": "MiniMax",
        "match_ids": {"minimax-m4"},
        "quota": "minimax",
    },
    {
        "id": "openai",
        "name": "GPT",
        "match_ids": {"_codex_session", "codex-official"},
        "quota": "openai",
    },
    {
        "id": "antigravity",
        "name": "Antigravity",
        "match_ids": {"_agy_session"},
        "quota": "antigravity",
    },
    {
        "id": "muse",
        "name": "Muse",
        "match_ids": set(),
        "quota": "muse",
    },
    {
        "id": "claude",
        "name": "Claude",
        "match_ids": {"_session", "claude-official", "claude-desktop-official"},
        "quota": None,
    },
    {
        "id": "workbuddy",
        "name": "WorkBuddy",
        "match_ids": {"_workbuddy_session"},
        "quota": "workbuddy",
    },
]

ID_TO_GROUP = {}
for group in PROVIDER_GROUPS:
    for pid in group["match_ids"]:
        ID_TO_GROUP[pid] = group["id"]

GROUP_BY_ID = {g["id"]: g for g in PROVIDER_GROUPS}

# 接口不返回套餐名的供应商，在设置弹窗里填套餐名，存进 config.json 的 plans。
PLAN_PROVIDER_IDS = ("glm", "kimi", "minimax", "antigravity", "claude")

DEFAULT_RATIO_CONFIG = {
    "note": "一个满 5 小时窗口会扣多少周/月额度百分比。保存后立即用于最快耗尽估算。空值表示暂不按该窗口估算。",
    "plans": {pid: "" for pid in PLAN_PROVIDER_IDS},
    "providers": {
        "glm": {
            "name": "智谱 GLM",
            "week": {
                "fullFiveHourCostPct": 20,
                "source": "官方：满 5 小时扣每周 20%。",
                "sourceUrl": "https://docs.bigmodel.cn/cn/coding-plan/overview",
                "confidence": "official",
            },
        },
        "kimi": {
            "name": "Kimi",
            "week": {
                "fullFiveHourCostPct": None,
                "source": "官方已取消周额度，可自填。",
                "sourceUrl": "https://www.kimi.com/code/docs/kimi-code/membership.html",
                "confidence": "official_cancelled",
            },
            "month": {
                "fullFiveHourCostPct": 8,
                "source": "社区实测：满 5 小时约占月额度 8%。",
                "sourceUrl": "https://linux.do/t/topic/3405450",
                "confidence": "community",
            },
        },
        "minimax": {
            "name": "MiniMax",
            "week": {
                "fullFiveHourCostPct": 10,
                "source": "官方：满 5 小时扣每周 10%。有加赠请改。",
                "sourceUrl": "https://mp.weixin.qq.com/s/o4KGGgtp32vRMecOYCbVmA",
                "confidence": "official_legacy",
            },
        },
        "openai": {
            "name": "GPT",
            "week": {
                "fullFiveHourCostPct": 16,
                "source": "社区实测：满 5 小时约扣每周 16%。",
                "sourceUrl": "https://www.reddit.com/r/codex/comments/1y9cp9c/codex_plus_5hour_vs_weekly_usage_limits/",
                "confidence": "community",
            },
        },
        "antigravity": {
            "name": "Antigravity",
            "geminiWeek": {
                "fullFiveHourCostPct": 25,
                "source": "社区口径：满 5 小时扣每周 25%。",
                "sourceUrl": "https://antigravity.google/docs/plans/",
                "confidence": "community",
            },
            "thirdWeek": {
                "fullFiveHourCostPct": 50,
                "source": "社区口径：满 5 小时扣每周 50%。",
                "sourceUrl": "https://wokey.ai/antigravity-limits",
                "confidence": "community",
            },
        },
    },
    "keepalive": {
        "enabled": False,
        "mode": "chain",
        "firstStart": "06:00",
        "stopAt": "02:00",
        "workStart": "09:00",
        "reserveHours": 2,
        "gpt": {"enabled": True, "model": "gpt-6-sol"},
        "gemini": {"enabled": True, "model": "gemini-3.5-flash-lite"},
    },
}

_quota_lock = threading.Lock()
_quota_cache = {"at": 0.0, "data": None}
_config_lock = threading.Lock()


def now_ts() -> int:
    return int(time.time())


def local_now() -> datetime:
    return datetime.now().astimezone()


def range_start(range_key: str) -> tuple[int, str]:
    now = local_now()
    if range_key == "today":
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        return int(start.timestamp()), "今日"
    if range_key == "30d":
        start = now - timedelta(days=30)
        return int(start.timestamp()), "30天"
    start = now - timedelta(days=7)
    return int(start.timestamp()), "7天"


def connect_db() -> sqlite3.Connection:
    if not DB_PATH.exists():
        raise FileNotFoundError("未找到 CC Switch 本地库")
    con = sqlite3.connect(local_os.sqlite_ro_uri(DB_PATH), uri=True, timeout=5)
    con.row_factory = sqlite3.Row
    return con


def load_provider_secrets() -> dict[str, dict]:
    """读取查询额度所需的本机配置。返回值不得写入接口响应。"""
    return sources.load_provider_secrets()


def http_json(url: str, token: str, timeout: int = 12) -> dict:
    headers = {
        "Authorization": token if token.lower().startswith("bearer ") else f"Bearer {token}",
        "Accept": "application/json",
        "User-Agent": "provider-usage-panel/1.0",
    }
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def parse_iso_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    text = value.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone()


def parse_ms_dt(value) -> datetime | None:
    if value in (None, "", 0, "0"):
        return None
    try:
        num = int(value)
    except (TypeError, ValueError):
        return None
    if num > 10_000_000_000:
        num = num / 1000
    return datetime.fromtimestamp(num).astimezone()


def format_reset(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    return dt.strftime("%m-%d %H:%M")


def parse_iso(value: str | None) -> str | None:
    dt = parse_iso_dt(value)
    return format_reset(dt) if dt else (value or None)


def parse_ms(value) -> str | None:
    return format_reset(parse_ms_dt(value))


def reset_ts(dt: datetime | None) -> int | None:
    if dt is None:
        return None
    return int(dt.timestamp())


def format_duration(hours: float | None) -> str:
    if hours is None:
        return "—"
    if hours < 0:
        hours = 0
    total_min = int(round(hours * 60))
    days, rem = divmod(total_min, 24 * 60)
    hrs, mins = divmod(rem, 60)
    parts = []
    if days:
        parts.append(f"{days}d")
    if hrs:
        parts.append(f"{hrs}h")
    if mins and not days:
        parts.append(f"{mins}min")
    return "".join(parts) or "<1min"


def pct(value) -> float | None:
    if value is None or value == "":
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if num <= 1:
        num *= 100
    return round(max(0.0, min(100.0, num)), 1)


def remaining_from_used_ratio(used_ratio) -> float | None:
    if used_ratio is None or used_ratio == "":
        return None
    try:
        used = float(used_ratio)
    except (TypeError, ValueError):
        return None
    if used > 1:
        used = used / 100
    return round(max(0.0, min(100.0, (1 - used) * 100)), 1)


def query_glm(secret: dict) -> dict:
    base = secret.get("base") or ""
    host = "https://api.z.ai" if "z.ai" in base else "https://open.bigmodel.cn"
    data = http_json(f"{host}/api/monitor/usage/quota/limit", secret["token"])
    limits = ((data.get("data") or {}).get("limits")) or []
    windows = []
    for item in limits:
        kind = item.get("type")
        unit = item.get("unit")
        number = item.get("number")
        used_pct = item.get("percentage")
        remaining_pct = None if used_pct is None else round(max(0.0, 100.0 - float(used_pct)), 1)
        reset_dt = parse_ms_dt(item.get("nextResetTime"))
        if kind == "TOKENS_LIMIT" and unit == 3 and number == 5:
            windows.append(
                {
                    "key": "5h",
                    "label": "5h",
                    "remainingPct": remaining_pct,
                    "resetAt": format_reset(reset_dt),
                    "resetTs": reset_ts(reset_dt),
                }
            )
        elif kind == "TOKENS_LIMIT" and unit == 6:
            windows.append(
                {
                    "key": "week",
                    "label": "每周",
                    "remainingPct": remaining_pct,
                    "resetAt": format_reset(reset_dt),
                    "resetTs": reset_ts(reset_dt),
                }
            )
    return {"available": True, "windows": windows, "error": None}


def query_kimi(secret: dict) -> dict:
    data = http_json("https://api.kimi.com/coding/v1/usages", secret["token"])
    usages = data.get("usages") or {}
    usage = data.get("usage") or {}
    windows = []
    five = usages.get("limit_5h") or {}
    five_reset = parse_iso_dt(five.get("reset_time"))
    windows.append(
        {
            "key": "5h",
            "label": "5h",
            "remainingPct": remaining_from_used_ratio(five.get("used_ratio")),
            "resetAt": format_reset(five_reset),
            "resetTs": reset_ts(five_reset),
        }
    )
    # 周额度只有老套餐才有。新套餐(usages 带 limit_month_*)官方已取消周额度,
    # 旧 usage 计数器会一直返回满额,不能当作周额度展示。
    week_remain = None
    week_reset = None
    seven = usages.get("limit_7d") or {}
    if seven.get("used_ratio") is not None:
        week_remain = remaining_from_used_ratio(seven.get("used_ratio"))
        week_reset = parse_iso_dt(seven.get("reset_time"))
    elif not usages.get("limit_month_total") and not usages.get("limit_month_code"):
        try:
            limit = float(usage.get("limit") or 0)
            remaining = float(usage.get("remaining") or 0)
            if limit > 0:
                week_remain = round(max(0.0, min(100.0, remaining / limit * 100)), 1)
                week_reset = parse_iso_dt(usage.get("resetTime"))
        except (TypeError, ValueError):
            week_remain = None
    if week_remain is not None:
        windows.append(
            {
                "key": "week",
                "label": "每周",
                "remainingPct": week_remain,
                "resetAt": format_reset(week_reset),
                "resetTs": reset_ts(week_reset),
            }
        )
    month = usages.get("limit_month_total") or {}
    month_reset = parse_iso_dt(month.get("reset_time"))
    windows.append(
        {
            "key": "month",
            "label": "每月",
            "remainingPct": remaining_from_used_ratio(month.get("used_ratio")),
            "resetAt": format_reset(month_reset),
            "resetTs": reset_ts(month_reset),
        }
    )
    return {"available": True, "windows": windows, "error": None}


def query_minimax(secret: dict) -> dict:
    data = http_json(
        "https://api.minimaxi.com/v1/api/openplatform/coding_plan/remains",
        secret["token"],
    )
    rows = data.get("model_remains") or []
    if not rows:
        msg = ((data.get("base_resp") or {}).get("status_msg")) or "未返回套餐剩余"
        return {"available": False, "windows": [], "error": msg}
    # 不区分模型：取各窗口最低剩余，避免高估可用额度
    five_vals = [r.get("current_interval_remaining_percent") for r in rows]
    week_vals = [r.get("current_weekly_remaining_percent") for r in rows]
    five = min((pct(v) for v in five_vals if pct(v) is not None), default=None)
    week = min((pct(v) for v in week_vals if pct(v) is not None), default=None)
    reset_5h = parse_ms_dt(rows[0].get("end_time"))
    reset_week = parse_ms_dt(rows[0].get("weekly_end_time"))
    return {
        "available": True,
        "windows": [
            {
                "key": "5h",
                "label": "5h",
                "remainingPct": five,
                "resetAt": format_reset(reset_5h),
                "resetTs": reset_ts(reset_5h),
            },
            {
                "key": "week",
                "label": "每周",
                "remainingPct": week,
                "resetAt": format_reset(reset_week),
                "resetTs": reset_ts(reset_week),
            },
        ],
        "error": None,
    }


def read_codex_auth() -> dict:
    path = local_os.codex_auth_path()
    if not path.exists():
        raise FileNotFoundError("本机未找到 GPT/Codex 登录")
    data = json.loads(path.read_text(encoding="utf-8"))
    tokens = data.get("tokens") or {}
    token = tokens.get("access_token")
    if not token:
        raise FileNotFoundError("本机 GPT/Codex 登录缺少可用凭证")
    return {"token": token, "account_id": tokens.get("account_id") or ""}


def read_cursor_token() -> str:
    token = local_os.read_cursor_keychain_token()
    if token:
        return token
    sdk_path = local_os.cursor_sdk_auth_path()
    if sdk_path.exists():
        try:
            token = (json.loads(sdk_path.read_text(encoding="utf-8")) or {}).get("apiKey")
            if token:
                return token
        except (OSError, json.JSONDecodeError):
            pass
    db = local_os.cursor_state_db()
    if db.exists():
        con = sqlite3.connect(local_os.sqlite_ro_uri(db), uri=True, timeout=5)
        try:
            row = con.execute("SELECT value FROM ItemTable WHERE key = 'cursorAuth/accessToken'").fetchone()
        finally:
            con.close()
        raw = row[0] if row else None
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8", "ignore")
        if isinstance(raw, str) and raw.startswith('"') and raw.endswith('"'):
            try:
                raw = json.loads(raw)
            except json.JSONDecodeError:
                pass
        if isinstance(raw, str) and raw.startswith("eyJ"):
            return raw
    raise FileNotFoundError("本机未找到可用的 Cursor 登录")


def remain_from_used_percent(used) -> float | None:
    if used is None or used == "":
        return None
    try:
        num = float(used)
    except (TypeError, ValueError):
        return None
    return round(max(0.0, min(100.0, 100.0 - num)), 1)


def window_from_seconds(seconds) -> str | None:
    try:
        sec = int(seconds)
    except (TypeError, ValueError):
        return None
    if sec == 18000:
        return "5h"
    if sec == 604800:
        return "week"
    if sec >= 20 * 24 * 3600:
        return "month"
    return None


def query_openai(_secret: dict | None = None) -> dict:
    auth = read_codex_auth()
    headers = {
        "Authorization": f"Bearer {auth['token']}",
        "Accept": "application/json",
        "User-Agent": "provider-usage-panel/1.0",
    }
    if auth.get("account_id"):
        headers["ChatGPT-Account-Id"] = auth["account_id"]
    req = urllib.request.Request("https://chatgpt.com/backend-api/wham/usage", headers=headers)
    with urllib.request.urlopen(req, timeout=12) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    rate = data.get("rate_limit") or {}
    windows = []
    for slot in ("primary_window", "secondary_window"):
        item = rate.get(slot) or {}
        key = window_from_seconds(item.get("limit_window_seconds"))
        if not key:
            continue
        reset_dt = parse_ms_dt(item.get("reset_at"))
        label = {"5h": "5h", "week": "每周", "month": "每月"}[key]
        windows.append(
            {
                "key": key,
                "label": label,
                "remainingPct": remain_from_used_percent(item.get("used_percent")),
                "resetAt": format_reset(reset_dt),
                "resetTs": reset_ts(reset_dt),
            }
        )
    if not windows:
        return {"available": False, "windows": [], "error": "GPT 套餐未返回额度窗口"}
    return {
        "available": True,
        "windows": windows,
        "plan": data.get("plan_type"),
        "error": None,
    }


def cursor_post(token: str, path: str) -> dict:
    req = urllib.request.Request(
        f"https://api2.cursor.sh{path}",
        data=b"{}",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Connect-Protocol-Version": "1",
            "User-Agent": "provider-usage-panel/1.0",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=12) as resp:
        return json.loads(resp.read().decode("utf-8"))


def query_cursor(_secret: dict | None = None) -> dict:
    token = read_cursor_token()
    usage = cursor_post(token, "/aiserver.v1.DashboardService/GetCurrentPeriodUsage")
    plan = {}
    try:
        plan = (cursor_post(token, "/aiserver.v1.DashboardService/GetPlanInfo") or {}).get("planInfo") or {}
    except Exception:
        plan = {}
    plan_usage = usage.get("planUsage") or {}
    reset_dt = parse_ms_dt(usage.get("billingCycleEnd") or plan.get("billingCycleEnd"))
    windows = []
    mapping = (
        ("month", "周期", plan_usage.get("totalPercentUsed")),
        ("auto", "Auto", plan_usage.get("autoPercentUsed")),
        ("api", "API", plan_usage.get("apiPercentUsed")),
    )
    for key, label, used in mapping:
        remain = remain_from_used_percent(used)
        if remain is None:
            continue
        windows.append(
            {
                "key": key,
                "label": label,
                "remainingPct": remain,
                "resetAt": format_reset(reset_dt),
                "resetTs": reset_ts(reset_dt),
            }
        )
    if not windows:
        return {"available": False, "windows": [], "error": "Cursor 套餐未返回额度"}
    return {
        "available": True,
        "windows": windows,
        "plan": plan.get("planName"),
        "error": None,
    }


def antigravity_processes() -> list[tuple[int, str]]:
    return local_os.list_antigravity_processes()


def antigravity_csrf(pid: int, command: str = "") -> str:
    return local_os.antigravity_csrf(pid, command)


def antigravity_ports(pid: int) -> list[int]:
    return local_os.antigravity_ports(pid)


def localhost_urlopen(req: urllib.request.Request, timeout: int):
    try:
        return urllib.request.urlopen(req, timeout=timeout)
    except Exception:
        url = req.full_url
        if not url.startswith("http://127.0.0.1:"):
            raise
        https_req = urllib.request.Request(
            "https://" + url[len("http://") :],
            data=req.data,
            headers=dict(req.header_items()),
            method=req.get_method(),
        )
        context = ssl._create_unverified_context()
        return urllib.request.urlopen(https_req, timeout=timeout, context=context)


def antigravity_post(port: int, csrf: str, path: str) -> dict:
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}",
        data=json.dumps(
            {
                "metadata": {
                    "ideName": "antigravity",
                    "extensionName": "antigravity",
                    "locale": "zh-CN",
                    "ideVersion": "unknown",
                }
            }
        ).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Connect-Protocol-Version": "1",
            "X-Codeium-Csrf-Token": csrf,
            "User-Agent": "provider-usage-panel/1.0",
        },
        method="POST",
    )
    with localhost_urlopen(req, 8) as resp:
        return json.loads(resp.read().decode("utf-8"))


def remain_from_fraction(value) -> float | None:
    if value is None or value == "":
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if num > 1:
        num = num / 100
    return round(max(0.0, min(100.0, num * 100)), 1)


def query_antigravity(_secret: dict | None = None) -> dict:
    servers = antigravity_processes()
    if not servers:
        raise FileNotFoundError("请先打开 Antigravity，再刷新本机套餐")
    last_error = "Antigravity 本机套餐未返回额度"
    for pid, _command in servers:
        csrf = antigravity_csrf(pid, _command)
        if not csrf:
            last_error = "Antigravity 已打开，但本机套餐接口缺少访问凭证"
            continue
        for port in antigravity_ports(pid):
            try:
                data = antigravity_post(
                    port,
                    csrf,
                    "/exa.language_server_pb.LanguageServerService/RetrieveUserQuotaSummary",
                )
            except Exception:
                continue
            groups = ((data.get("response") or {}).get("groups")) or data.get("groups") or []
            windows = []
            for group in groups:
                name = str(group.get("displayName") or "")
                if "gemini" in name.lower():
                    prefix, short = "gemini", "Gemini"
                else:
                    prefix, short = "third", "Claude/GPT"
                for bucket in group.get("buckets") or []:
                    window = str(bucket.get("window") or "")
                    remain = bucket.get("remainingFraction")
                    if remain is None and isinstance(bucket.get("remaining"), dict):
                        remain = bucket["remaining"].get("remainingFraction")
                    remaining = remain_from_fraction(remain)
                    if remaining is None:
                        continue
                    if window in {"5h", "fiveHour", "session"}:
                        key, label = f"{prefix}_5h", f"{short}·5h"
                    elif window in {"weekly", "week"}:
                        key, label = f"{prefix}_week", f"{short}·每周"
                    else:
                        continue
                    reset_dt = parse_iso_dt(bucket.get("resetTime"))
                    windows.append(
                        {
                            "key": key,
                            "label": label,
                            "remainingPct": remaining,
                            "resetAt": format_reset(reset_dt),
                            "resetTs": reset_ts(reset_dt),
                        }
                    )
            if windows:
                return {"available": True, "windows": windows, "plan": None, "error": None}
    raise FileNotFoundError(last_error)


# ── WorkBuddy：经本机 WBIPC 查询套餐积分（只读，协议同 CC Switch）───────────
WBIPC_DISCOVERY = local_os.workbuddy_endpoint()
WBIPC_PIPE = "wb.request"
WBIPC_METHOD = "http.fetch"
WBIPC_TIMEOUT_SEC = 15
WBIPC_MAX_FRAME = 1024 * 1024

WORKBUDDY_FREE_CODES = [
    "TCACA_code_001_PqouKr6QWV",
    "TCACA_code_008_cfWoLwvjU4",
    "TCACA_code_035_ArVxJcGDsm",
    "TCACA_code_006_DbXS0lrypC",
    "TCACA_code_039_KRcQj7wUat",
    "TCACA_code_040_mi9rCYg46x",
    "TCACA_code_007_nzdH5h4Nl0",
    "TCACA_code_028_NtpWi0jzXs",
    "TCACA_code_037_WxOD3MpI2o",
    "TCACA_code_029_6wCGEWquYy",
    "TCACA_code_030_BjSt89qTvr",
]
WORKBUDDY_PAID_CODES = [
    "TCACA_code_002_AkiJS3ZHF5",
    "TCACA_code_005_maRGyrHhw1",
    "TCACA_code_003_FAnt7lcmRT",
    "TCACA_code_023_4xbGhMrE6q",
    "TCACA_code_026_BaESVICNoi",
    "TCACA_code_027_0FCGVA6vSa",
    "TCACA_code_043_6oIkxT7Z0S",
    "TCACA_code_009_0XmEQc2xOf",
    "TCACA_code_038_OhvqZtiPKr",
    "TCACA_code_036_lupO5WgNdG",
]


class WorkBuddyNotRunning(Exception):
    pass


class WorkBuddyNotSignedIn(Exception):
    pass


def _wb_b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _wb_proof(ticket: str, server: bool, endpoint: str, client_nonce: str, server_nonce: str) -> bytes:
    domain = b"wbipc-s" if server else b"wbipc-c"
    mac = hmac.new(ticket.encode("utf-8"), digestmod=hashlib.sha256)
    for part in (domain, b"1", endpoint.encode("utf-8"), client_nonce.encode("utf-8"), server_nonce.encode("utf-8")):
        mac.update(struct.pack(">I", len(part)))
        mac.update(part)
    return mac.digest()


class _WbSession:
    """WBIPC 行分隔 JSON 帧会话：发现文件握手后代理 http.fetch。"""

    def __init__(self, endpoint: str, ticket: str):
        self.endpoint = endpoint
        self.ticket = ticket
        self._id = 0
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(WBIPC_TIMEOUT_SEC)
        try:
            self.sock.connect(endpoint)
        except OSError as exc:
            self.sock.close()
            if exc.errno in (errno.ENOENT, errno.ECONNREFUSED):
                raise WorkBuddyNotRunning()
            raise
        self.rfile = self.sock.makefile("rb")
        self.wfile = self.sock.makefile("wb")
        self.channel = self._handshake()

    def close(self):
        for handle in (self.rfile, self.wfile, self.sock):
            try:
                handle.close()
            except Exception:
                pass

    def _send(self, frame):
        self.wfile.write(json.dumps(frame, separators=(",", ":")).encode("utf-8") + b"\n")
        self.wfile.flush()

    def _recv(self):
        while True:
            line = self.rfile.readline(WBIPC_MAX_FRAME + 2)
            if not line:
                raise ConnectionError("WorkBuddy 本地接口断开了")
            if len(line) > WBIPC_MAX_FRAME:
                raise ValueError("WorkBuddy 回包太大")
            line = line.strip()
            if line:
                return json.loads(line)

    def _next_id(self):
        self._id += 1
        return self._id

    def _response(self, frame_id):
        while True:
            frame = self._recv()
            if frame.get("id") != frame_id:
                continue
            error = frame.get("error")
            if error:
                code = str((error or {}).get("code") or "")
                if code == "E_NOT_CONNECTED":
                    raise WorkBuddyNotSignedIn()
                raise RuntimeError(f"WorkBuddy 本地接口拒绝了请求（{code or 'unknown'}）")
            return frame.get("result") or {}

    def _handshake(self):
        client_nonce = _wb_b64(uuid.uuid4().bytes)
        ticket_id = hashlib.sha256(self.ticket.encode("utf-8")).hexdigest()[:16]
        self._send({
            "type": "session_hello",
            "protocol_min": 1,
            "protocol_max": 1,
            "client_nonce": client_nonce,
            "ticket_id": ticket_id,
            "client": {"kind": "external", "id": "quota-panel", "version": "1.0"},
        })
        challenge = self._recv()
        ctype = challenge.get("type")
        if ctype == "session_hello_error":
            raise RuntimeError(f"WorkBuddy 拒绝了握手（{challenge.get('code') or 'rejected'}）")
        if ctype != "session_challenge":
            raise RuntimeError("WorkBuddy 握手异常")
        server_nonce = str(challenge.get("server_nonce") or "")
        server_proof = str(challenge.get("server_proof") or "")
        if not server_nonce:
            raise RuntimeError("WorkBuddy 握手异常")
        expected = _wb_proof(self.ticket, True, self.endpoint, client_nonce, server_nonce)
        try:
            given = base64.urlsafe_b64decode(server_proof + "=" * (-len(server_proof) % 4))
        except Exception:
            given = b""
        if not hmac.compare_digest(given, expected):
            raise RuntimeError("WorkBuddy 本地接口没能证明自己")
        client_proof = _wb_b64(_wb_proof(self.ticket, False, self.endpoint, client_nonce, server_nonce))
        self._send({"type": "session_prove", "client_proof": client_proof})
        ack = self._recv()
        if ack.get("type") != "session_hello_ack":
            raise RuntimeError("WorkBuddy 握手被拒绝")
        self._send({
            "jsonrpc": "2.0",
            "id": self._next_id(),
            "method": "broker/GetPipe",
            "params": {"pipe": WBIPC_PIPE},
        })
        pipe = self._response(self._id)
        channel = str(pipe.get("channel") or "")
        methods = pipe.get("methods") or []
        if WBIPC_METHOD not in methods:
            raise WorkBuddyNotSignedIn()
        if not channel:
            raise RuntimeError("WorkBuddy 没有可用的请求通道")
        return channel

    def post(self, path, body):
        frame_id = self._next_id()
        self._send({
            "jsonrpc": "2.0",
            "id": frame_id,
            "method": f"{self.channel}/{WBIPC_METHOD}",
            "mode": "call",
            "params": {
                "method": "POST",
                "path": path,
                "headers": {"content-type": "application/json", "accept": "application/json"},
                "body_b64": base64.b64encode(json.dumps(body).encode("utf-8")).decode("ascii"),
            },
        })
        result = self._response(frame_id)
        status = int(result.get("status") or 0)
        if status in (401, 403):
            raise WorkBuddyNotSignedIn()
        if not (200 <= status < 300):
            raise RuntimeError(f"额度接口返回 HTTP {status}")
        raw = result.get("body_b64") or ""
        return json.loads(base64.b64decode(raw).decode("utf-8"))


def _wb_business_data(doc):
    code = doc.get("code")
    try:
        code = int(code)
    except (TypeError, ValueError):
        code = None
    data = doc.get("data")
    if code == 0 and isinstance(data, dict):
        return data
    raise RuntimeError(f"额度接口返回错误（code={code if code is not None else '?'}）")


def _wb_count(value) -> float:
    if isinstance(value, (int, float)):
        num = float(value)
    elif isinstance(value, str):
        try:
            num = float(value.strip())
        except ValueError:
            return 0.0
    else:
        return 0.0
    return num if math.isfinite(num) and num > 0 else 0.0


def _wb_billing_ts(value):
    """计费时间：毫秒数或北京时间 YYYY-MM-DD HH:MM:SS → unix 秒。"""
    ms = None
    if isinstance(value, (int, float)):
        ms = int(value)
    elif isinstance(value, str):
        text = value.strip()
        if text.isdigit():
            ms = int(text)
        else:
            try:
                dt = datetime.strptime(text, "%Y-%m-%d %H:%M:%S").replace(
                    tzinfo=timezone(timedelta(hours=8))
                )
                ms = int(dt.timestamp() * 1000)
            except ValueError:
                ms = None
    if not ms or ms <= 0:
        return None
    return ms / 1000


def _workbuddy_reset_ts(session, codes):
    """从套餐明细里找最早的有效重置/到期时间。"""
    requests = []
    if any(c in WORKBUDDY_FREE_CODES for c in codes):
        today = local_now().strftime("%Y-%m-%d")
        requests.append(("/billing/meter/get-user-resource-free-packages", {
            "PageNumber": 1,
            "PageSize": 200,
            "PackageCodes": WORKBUDDY_FREE_CODES,
            "Status": [0, 3],
            "SlicePeriodStartTime": f"{today} 00:00:00",
            "SlicePeriodEndTime": f"{today} 23:59:59",
        }))
    if any(c in WORKBUDDY_PAID_CODES for c in codes):
        requests.append(("/billing/meter/get-user-resource-paid-packages", {
            "PageNumber": 1,
            "PageSize": 200,
            "PackageCodes": WORKBUDDY_PAID_CODES,
            "Status": [0, 3],
            "NeedRenewInfo": True,
        }))
    now = time.time()
    far_future = 10 * 365 * 24 * 3600
    best = None
    seen = set()
    for path, body in requests:
        data = _wb_business_data(session.post(path, body))
        for account in data.get("Accounts") or []:
            rid = account.get("ResourceId")
            if rid:
                if rid in seen:
                    continue
                seen.add(rid)
            if account.get("CapacityType") == 4 and account.get("SlicePeriodUsageDetails"):
                continue
            credits = _wb_count(account.get("CapacityRemainPrecise")) if _wb_count(account.get("CapacitySizePrecise")) else 0.0
            if credits <= 0:
                credits = _wb_count(account.get("CycleCapacityRemainPrecise")) or _wb_count(account.get("CycleCapacityRemain"))
            if credits <= 0:
                continue
            resource_end = _wb_billing_ts(account.get("DeductionEndTime"))
            if resource_end is None:
                resource_end = _wb_billing_ts(account.get("ExpiredTime"))
            cycle_end = _wb_billing_ts(account.get("CycleEndTime"))
            ends = [e for e in (resource_end, cycle_end) if e]
            if not ends:
                continue
            expires = min(ends)
            if expires - now >= far_future:
                continue
            if best is None or expires < best:
                best = expires
    return best


def _workbuddy_personal_result(session, data):
    total = remaining = 0.0
    codes = []
    for package in data.get("Packages") or []:
        total += _wb_count(package.get("CycleTotalCapacity"))
        remaining += _wb_count(package.get("CycleRemainCapacity"))
        code = package.get("PackageCode")
        if code:
            codes.append(code)
    reset_ts_value = None
    try:
        reset_ts_value = _workbuddy_reset_ts(session, codes)
    except Exception:
        reset_ts_value = None
    plan = str(data.get("SubscriptionPackageName") or "").strip() or None
    if total > 0:
        remaining_pct = round(max(0.0, min(100.0, remaining / total * 100)), 1)
        reset_dt = datetime.fromtimestamp(reset_ts_value).astimezone() if reset_ts_value else None
        windows = [{
            "key": "cycle",
            "label": "周期",
            "remainingPct": remaining_pct,
            "resetAt": format_reset(reset_dt) if reset_dt else None,
            "resetTs": int(reset_ts_value) if reset_ts_value else None,
            "credits": {"remaining": round(remaining, 1), "total": round(total, 1)},
        }]
    else:
        windows = [{"key": "cycle", "label": "周期", "remainingPct": None, "resetAt": None, "resetTs": None}]
    return {"available": True, "windows": windows, "plan": plan, "error": None}


def _workbuddy_enterprise_result(session):
    try:
        data = _wb_business_data(session.post("/v2/billing/meter/get-enterprise-user-usage", {}))
    except WorkBuddyNotSignedIn:
        raise
    except Exception:
        return {"available": False, "windows": [], "error": "企业额度查询失败"}
    limit = data.get("limitNum")
    if limit is None:
        limit = data.get("limit_num")
    try:
        limit = float(limit)
    except (TypeError, ValueError):
        return {"available": False, "windows": [], "error": "企业额度接口没给限额"}
    used = _wb_count(data.get("credit") if data.get("credit") is not None else data.get("used_num"))
    end_ts = _wb_billing_ts(data.get("cycleEndTime") if data.get("cycleEndTime") is not None else data.get("cycle_end_time"))
    reset_dt = datetime.fromtimestamp(end_ts).astimezone() if end_ts else None
    if limit < 0:
        window = {"key": "cycle", "label": "周期·不限", "remainingPct": None, "resetAt": format_reset(reset_dt) if reset_dt else None, "resetTs": int(end_ts) if end_ts else None}
    else:
        remaining = max(0.0, limit - used)
        remaining_pct = round(max(0.0, min(100.0, remaining / limit * 100)), 1) if limit > 0 else 0.0
        window = {
            "key": "cycle",
            "label": "周期",
            "remainingPct": remaining_pct,
            "resetAt": format_reset(reset_dt) if reset_dt else None,
            "resetTs": int(end_ts) if end_ts else None,
            "credits": {"remaining": round(remaining, 1), "total": round(limit, 1)},
        }
    return {"available": True, "windows": [window], "plan": "企业版", "error": None}


def query_workbuddy(_secret=None) -> dict:
    try:
        discovery = json.loads(WBIPC_DISCOVERY.read_text(encoding="utf-8"))
        endpoint = str(discovery.get("endpoint") or "").strip()
        ticket = str(discovery.get("ticket") or "").strip()
        if not endpoint or not ticket:
            raise WorkBuddyNotRunning()
    except (FileNotFoundError, PermissionError, WorkBuddyNotRunning):
        return {"available": False, "windows": [], "error": "WorkBuddy 未运行，打开后刷新"}
    except json.JSONDecodeError:
        return {"available": False, "windows": [], "error": "WorkBuddy 本地接口信息不完整"}
    try:
        session = _WbSession(endpoint, ticket)
    except WorkBuddyNotRunning:
        return {"available": False, "windows": [], "error": "WorkBuddy 未运行，打开后刷新"}
    except Exception:
        return {"available": False, "windows": [], "error": "WorkBuddy 本地接口连不上"}
    try:
        try:
            data = _wb_business_data(session.post("/billing/meter/get-user-resource-summary", {}))
        except WorkBuddyNotSignedIn:
            return {"available": False, "windows": [], "error": "WorkBuddy 未登录"}
        if "Packages" not in data:
            return _workbuddy_enterprise_result(session)
        return _workbuddy_personal_result(session, data)
    except WorkBuddyNotSignedIn:
        return {"available": False, "windows": [], "error": "WorkBuddy 未登录"}
    except Exception:
        return {"available": False, "windows": [], "error": "WorkBuddy 额度查询失败"}
    finally:
        session.close()


MUSE_HOME = "https://muse.ai/"
MUSE_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
MUSE_CHUNK_LIMIT = 192
MUSE_ACTION_RE = re.compile(
    r'createServerReference\)?\(\s*"([0-9a-f]{40,})"[^"]{0,240}"fetchSubscriptionAction"'
)
MUSE_CHUNK_RE = re.compile(r"(?:/_next/)?static/(?:immutable/)?chunks/[^\"'\s>]+\.js")
_muse_action_id: str | None = None
_muse_lock = threading.Lock()

CHROME_COOKIE_ROOTS = local_os.chrome_cookie_roots()
SAFARI_COOKIE_PATHS = local_os.safari_cookie_paths()


def _openssl_bin() -> str:
    for candidate in ("/usr/bin/openssl", "/opt/homebrew/bin/openssl", "openssl"):
        if candidate == "openssl" or Path(candidate).exists():
            return candidate
    return "openssl"


def _chrome_safe_storage_key(account: str, service: str, root: Path | None = None) -> bytes | None:
    if local_os.IS_WINDOWS:
        return local_os.windows_chrome_aes_key(root) if root else None
    password = local_os.mac_chrome_safe_storage_password(account, service)
    if not password:
        return None
    return hashlib.pbkdf2_hmac("sha1", password.encode("utf-8"), b"saltysalt", 1003, dklen=16)


def _aes128_cbc_decrypt(key: bytes, data: bytes) -> bytes | None:
    if not data or len(data) % 16:
        return None
    try:
        proc = subprocess.run(
            [
                _openssl_bin(),
                "enc",
                "-d",
                "-aes-128-cbc",
                "-K",
                key.hex(),
                "-iv",
                (b" " * 16).hex(),
                "-nopad",
            ],
            input=data,
            capture_output=True,
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0 or not proc.stdout:
        return None
    plain = proc.stdout
    pad = plain[-1]
    if 1 <= pad <= 16 and plain.endswith(bytes([pad]) * pad):
        plain = plain[:-pad]
    return plain


def _decode_chrome_cookie(encrypted: bytes, key: bytes | None) -> str | None:
    if not encrypted:
        return None
    if local_os.IS_WINDOWS and (encrypted.startswith(b"v10") or encrypted.startswith(b"v11") or encrypted.startswith(b"v20")):
        return local_os.decrypt_windows_chrome_cookie(encrypted, key)
    if encrypted.startswith(b"v10") or encrypted.startswith(b"v11"):
        if not key:
            return None
        plain = _aes128_cbc_decrypt(key, encrypted[3:])
        if not plain:
            return None
        for candidate in (plain, plain[32:] if len(plain) > 32 else b""):
            try:
                text = candidate.decode("utf-8")
            except UnicodeDecodeError:
                continue
            if text and all(32 <= ord(ch) < 127 or ch in "\t" for ch in text):
                return text
        return None
    try:
        return encrypted.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _copy_sqlite(src: Path, dest_dir: Path) -> Path:
    dest = dest_dir / src.name
    shutil.copy2(src, dest)
    for suffix in ("-wal", "-shm"):
        side = Path(str(src) + suffix)
        if side.exists():
            shutil.copy2(side, Path(str(dest) + suffix))
    return dest


def _chrome_profile_dirs(root: Path) -> list[Path]:
    names = ["Default"] + [f"Profile {i}" for i in range(1, 12)]
    found = []
    try:
        for child in root.iterdir():
            if child.is_dir() and (child.name == "Default" or child.name.startswith("Profile ")):
                found.append(child)
    except OSError:
        found = [root / name for name in names]
    return found or [root / name for name in names]


def _chrome_cookie_db(profile: Path) -> Path | None:
    for candidate in (profile / "Cookies", profile / "Network" / "Cookies"):
        try:
            if candidate.exists():
                return candidate
        except OSError:
            return candidate
    return None


def _muse_cookie_header(pairs: list[tuple[str, str]]) -> str:
    seen = {}
    for name, value in pairs:
        if name and value and name not in seen:
            seen[name] = value
    return "; ".join(f"{name}={value}" for name, value in seen.items())


def _read_chrome_muse_sessions() -> tuple[list[str], str | None]:
    sessions = []
    permission_error = None
    for account, service, root in CHROME_COOKIE_ROOTS:
        try:
            root_exists = root.exists()
        except OSError as exc:
            permission_error = permission_error or str(exc)
            continue
        if not root_exists:
            continue
        key = _chrome_safe_storage_key(account, service, root)
        for profile in _chrome_profile_dirs(root):
            db = _chrome_cookie_db(profile)
            if db is None:
                continue
            tmp_dir = Path(tempfile.mkdtemp(prefix="muse-cookies-"))
            try:
                copied = _copy_sqlite(db, tmp_dir)
                con = sqlite3.connect(local_os.sqlite_ro_uri(copied), uri=True, timeout=5)
                try:
                    rows = con.execute(
                        "SELECT host_key, name, value, encrypted_value FROM cookies "
                        "WHERE host_key LIKE '%muse.ai%'"
                    ).fetchall()
                finally:
                    con.close()
            except PermissionError as exc:
                permission_error = str(exc)
                continue
            except OSError as exc:
                if getattr(exc, "errno", None) in {errno.EPERM, errno.EACCES}:
                    permission_error = str(exc)
                continue
            except sqlite3.Error:
                continue
            finally:
                shutil.rmtree(tmp_dir, ignore_errors=True)
            pairs = []
            for host, name, value, encrypted in rows:
                host_text = str(host or "")
                if "muse.ai" not in host_text:
                    continue
                cookie_value = value if isinstance(value, str) and value else None
                if not cookie_value and isinstance(encrypted, bytes):
                    cookie_value = _decode_chrome_cookie(encrypted, key)
                elif not cookie_value and isinstance(encrypted, str) and encrypted:
                    cookie_value = encrypted
                if cookie_value:
                    pairs.append((str(name), cookie_value))
            header = _muse_cookie_header(pairs)
            if header:
                sessions.append(header)
    return sessions, permission_error


def _parse_safari_binarycookies(raw: bytes) -> list[tuple[str, str, str]]:
    if len(raw) < 8 or raw[:4] != b"cook":
        return []
    page_count = struct.unpack(">I", raw[4:8])[0]
    offset = 8
    page_sizes = []
    for _ in range(page_count):
        if offset + 4 > len(raw):
            return []
        page_sizes.append(struct.unpack(">I", raw[offset : offset + 4])[0])
        offset += 4
    cookies = []
    for size in page_sizes:
        page = raw[offset : offset + size]
        offset += size
        if len(page) < 8:
            continue
        cookie_count = struct.unpack("<I", page[4:8])[0]
        cursor = 8
        offsets = []
        for _ in range(cookie_count):
            if cursor + 4 > len(page):
                break
            offsets.append(struct.unpack("<I", page[cursor : cursor + 4])[0])
            cursor += 4
        for cookie_off in offsets:
            if cookie_off + 32 > len(page):
                continue
            cookie_size = struct.unpack("<I", page[cookie_off : cookie_off + 4])[0]
            blob = page[cookie_off : cookie_off + cookie_size]
            if len(blob) < 32:
                continue
            domain_off, name_off, path_off, value_off = struct.unpack("<IIII", blob[16:32])

            def cstring(start: int) -> str:
                if start <= 0 or start >= len(blob):
                    return ""
                end = blob.find(b"\x00", start)
                if end < 0:
                    end = len(blob)
                return blob[start:end].decode("utf-8", "ignore")

            cookies.append((cstring(domain_off), cstring(name_off), cstring(value_off)))
    return cookies


def _read_safari_muse_sessions() -> tuple[list[str], str | None]:
    permission_error = None
    for path in SAFARI_COOKIE_PATHS:
        try:
            exists = path.exists()
        except OSError as exc:
            permission_error = str(exc)
            continue
        if not exists:
            continue
        try:
            raw = path.read_bytes()
        except PermissionError as exc:
            permission_error = str(exc)
            continue
        except OSError as exc:
            if getattr(exc, "errno", None) in {errno.EPERM, errno.EACCES}:
                permission_error = str(exc)
            continue
        pairs = [
            (name, value)
            for domain, name, value in _parse_safari_binarycookies(raw)
            if "muse.ai" in domain and name and value
        ]
        header = _muse_cookie_header(pairs)
        if header:
            return [header], None
    return [], permission_error


def muse_web_sessions() -> list[str]:
    chrome_sessions, chrome_perm = _read_chrome_muse_sessions()
    safari_sessions, safari_perm = _read_safari_muse_sessions()
    sessions = []
    for header in chrome_sessions + safari_sessions:
        if header not in sessions:
            sessions.append(header)
    if sessions:
        return sessions
    if chrome_perm or safari_perm:
        raise FileNotFoundError("无法读取浏览器登录，请在系统设置中给终端打开完全磁盘访问权限")
    raise FileNotFoundError("本机浏览器未登录 muse.ai")


def _muse_request(url: str, cookie: str | None = None, data: bytes | None = None, headers: dict | None = None, timeout: int = 12):
    req_headers = {
        "User-Agent": MUSE_UA,
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    }
    if cookie:
        req_headers["Cookie"] = cookie
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, data=data, headers=req_headers, method="POST" if data is not None else "GET")
    return urllib.request.urlopen(req, timeout=timeout)


def _muse_logged_in_html(cookie: str) -> str:
    try:
        with _muse_request(MUSE_HOME, cookie=cookie, timeout=12) as resp:
            final_url = resp.geturl()
            html = resp.read().decode("utf-8", "ignore")
    except urllib.error.HTTPError as exc:
        if exc.code in {401, 403}:
            raise FileNotFoundError("muse.ai 登录已失效，请重新打开网页登录") from exc
        raise
    if "auth.muse.ai" in final_url or '"kind":"loggedOut"' in html or '"kind": "loggedOut"' in html:
        raise FileNotFoundError("muse.ai 登录已失效，请重新打开网页登录")
    return html


def _muse_chunk_urls(html: str) -> list[str]:
    urls = []
    for match in MUSE_CHUNK_RE.findall(html):
        path = match if match.startswith("/") else "/" + match.lstrip("/")
        if not path.startswith("/_next/"):
            path = "/_next/" + path[len("/static/") :] if path.startswith("/static/") else path
            if not path.startswith("/_next/"):
                path = "/_next" + path
        url = "https://muse.ai" + path
        if url not in urls:
            urls.append(url)
        if len(urls) >= MUSE_CHUNK_LIMIT:
            break
    return urls


def _muse_find_action_in_text(text: str) -> str | None:
    match = MUSE_ACTION_RE.search(text)
    if match:
        return match.group(1)
    if "fetchSubscriptionAction" not in text:
        return None
    nearby = re.search(r'"([0-9a-f]{40,})"[^"]{0,240}fetchSubscriptionAction', text)
    if nearby:
        return nearby.group(1)
    nearby = re.search(r'fetchSubscriptionAction[^"]{0,240}"([0-9a-f]{40,})"', text)
    return nearby.group(1) if nearby else None


def _muse_discover_action(html: str) -> str:
    found = _muse_find_action_in_text(html)
    if found:
        return found
    urls = _muse_chunk_urls(html)
    if not urls:
        raise RuntimeError("muse.ai 页面未返回脚本")

    def fetch_chunk(url: str) -> str:
        try:
            with _muse_request(url, timeout=12) as resp:
                return resp.read().decode("utf-8", "ignore")
        except Exception:
            return ""

    with ThreadPoolExecutor(max_workers=8) as pool:
        for text in pool.map(fetch_chunk, urls):
            found = _muse_find_action_in_text(text)
            if found:
                return found
    raise RuntimeError("muse.ai 用量入口已变化")


def _flight_rows(text: str) -> dict[str, object]:
    rows: dict[str, object] = {}
    for line in text.splitlines():
        if ":" not in line:
            continue
        key, payload = line.split(":", 1)
        key = key.strip()
        if not key:
            continue
        try:
            rows[key] = json.loads(payload)
        except json.JSONDecodeError:
            rows[key] = payload
    return rows


def _resolve_flight(node, rows: dict[str, object], depth: int = 0):
    if depth > 24:
        return node
    if isinstance(node, str) and node.startswith("$") and len(node) > 1 and node[1] not in {"D", "n"}:
        ref = node[1:]
        if ref[:1] in {"@", "L"}:
            ref = ref[1:]
        ref = ref.split(":", 1)[0]
        if ref in rows:
            return _resolve_flight(rows[ref], rows, depth + 1)
    if isinstance(node, dict):
        return {key: _resolve_flight(value, rows, depth + 1) for key, value in node.items()}
    if isinstance(node, list):
        return [_resolve_flight(value, rows, depth + 1) for value in node]
    return node


def _muse_subscription_from_flight(text: str) -> dict | None:
    rows = _flight_rows(text)
    for row in rows.values():
        resolved = _resolve_flight(row, rows)
        if isinstance(resolved, dict) and resolved.get("success") is True and isinstance(resolved.get("subscription"), dict):
            return resolved["subscription"]
        if isinstance(resolved, dict) and isinstance(resolved.get("subscription"), dict) and "usage" in resolved["subscription"]:
            return resolved["subscription"]
    match = re.search(r'"subscription"\s*:\s*(\{.*\})\s*\}?\s*$', text, re.S)
    if match:
        try:
            data = json.loads(match.group(1))
            if isinstance(data, dict):
                return data
        except json.JSONDecodeError:
            return None
    return None


def _muse_plan_name(subscription: dict) -> str | None:
    label = str(subscription.get("usageRowLabel") or "").strip()
    tier = subscription.get("tier") if isinstance(subscription.get("tier"), dict) else {}
    code = str(tier.get("tierCode") or "")
    name = str(tier.get("name") or "").strip()
    mapping = {
        "HATCH_FREE": "免费版",
        "PRODUCT_TIER_1": "Power",
        "PRODUCT_TIER_2": "Maximum",
    }
    if "免费" in label or code == "HATCH_FREE" or name in {"Muse Free", "Free", "Free plan"}:
        return "免费版"
    if label:
        return label.replace(" plan", "").replace(" Plan", "")
    return mapping.get(code) or name or None


def _muse_used_percent(value) -> float | None:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return max(0.0, min(100.0, num))


def _muse_extra_window(subscription: dict) -> dict | None:
    label = str(subscription.get("topupRowValueLabel") or "").strip()
    balance = subscription.get("topupBalance")
    total = subscription.get("topupTotal")
    try:
        balance_num = float(balance)
    except (TypeError, ValueError):
        balance_num = 0.0
    try:
        total_num = float(total)
    except (TypeError, ValueError):
        total_num = 0.0
    if not label and balance_num <= 0 and total_num <= 0:
        return None
    used = None
    match = re.search(r"([0-9]+(?:\.[0-9]+)?)\s*%", label)
    if match and ("用" in label or "used" in label.lower()):
        used = _muse_used_percent(match.group(1))
    remain = None
    if used is not None:
        remain = round(100.0 - used, 1)
    elif total_num > 0:
        remain = round(max(0.0, min(100.0, balance_num / total_num * 100.0)), 1)
    elif balance_num > 0:
        remain = 100.0
    value_text = None
    remain_match = re.search(r"剩余\s*([0-9.]+)\s*亿", label)
    if remain_match:
        value_text = f"剩 {remain_match.group(1)}亿"
    else:
        left_match = re.search(r"([0-9.]+)\s*B tokens left", label, re.I)
        if left_match:
            value_text = f"剩 {left_match.group(1)}B"
    window = {
        "key": "extra",
        "label": "额外",
        "remainingPct": remain,
        "resetAt": None,
        "resetTs": None,
    }
    if value_text:
        window["valueText"] = value_text
    return window


def _muse_post_subscription(cookie: str, action_id: str) -> dict:
    headers = {
        "Accept": "text/x-component",
        "Content-Type": "text/plain;charset=UTF-8",
        "Next-Action": action_id,
        "Origin": "https://muse.ai",
        "Referer": "https://muse.ai/",
        "Sec-Fetch-Dest": "empty",
        "Sec-Fetch-Mode": "cors",
        "Sec-Fetch-Site": "same-origin",
    }
    try:
        with _muse_request(
            MUSE_HOME,
            cookie=cookie,
            data=b'[{"includeAgreement":true}]',
            headers=headers,
            timeout=15,
        ) as resp:
            final_url = resp.geturl()
            body = resp.read().decode("utf-8", "ignore")
            status = getattr(resp, "status", 200)
    except urllib.error.HTTPError as exc:
        if exc.code in {401, 403}:
            raise FileNotFoundError("muse.ai 登录已失效，请重新打开网页登录") from exc
        if exc.code in {400, 404, 409}:
            raise RuntimeError("stale-action") from exc
        raise
    if "auth.muse.ai" in final_url:
        raise FileNotFoundError("muse.ai 登录已失效，请重新打开网页登录")
    if status in {400, 404, 409}:
        raise RuntimeError("stale-action")
    subscription = _muse_subscription_from_flight(body)
    if not subscription:
        raise RuntimeError("muse.ai 未返回用量")
    return subscription


def _muse_quota_from_subscription(subscription: dict) -> dict:
    usage = subscription.get("usage") if isinstance(subscription.get("usage"), dict) else {}
    used = _muse_used_percent(usage.get("percentUsed"))
    if used is None:
        return {"available": False, "windows": [], "plan": _muse_plan_name(subscription), "error": "muse.ai 未返回周用量"}
    reset_dt = parse_ms_dt(usage.get("resetsAt"))
    windows = [
        {
            "key": "week",
            "label": "每周",
            "remainingPct": round(100.0 - used, 1),
            "resetAt": format_reset(reset_dt),
            "resetTs": reset_ts(reset_dt),
        }
    ]
    extra = _muse_extra_window(subscription)
    if extra:
        windows.append(extra)
    return {
        "available": True,
        "windows": windows,
        "plan": _muse_plan_name(subscription),
        "error": None,
    }


def query_muse(_secret: dict | None = None) -> dict:
    global _muse_action_id
    sessions = muse_web_sessions()
    last_error = "muse.ai 用量读取失败"
    for cookie in sessions:
        try:
            html = _muse_logged_in_html(cookie)
            with _muse_lock:
                action_id = _muse_action_id
            if not action_id:
                action_id = _muse_discover_action(html)
            try:
                subscription = _muse_post_subscription(cookie, action_id)
            except RuntimeError as exc:
                if str(exc) != "stale-action":
                    raise
                action_id = _muse_discover_action(html)
                subscription = _muse_post_subscription(cookie, action_id)
            with _muse_lock:
                _muse_action_id = action_id
            return _muse_quota_from_subscription(subscription)
        except FileNotFoundError as exc:
            last_error = str(exc)
            continue
        except Exception:
            last_error = "muse.ai 用量读取失败"
            continue
    raise FileNotFoundError(last_error)


QUOTA_FUNCS = {
    "glm": query_glm,
    "kimi": query_kimi,
    "minimax": query_minimax,
    "openai": query_openai,
    "cursor": query_cursor,
    "antigravity": query_antigravity,
    "workbuddy": query_workbuddy,
    "muse": query_muse,
}
LOCAL_QUOTA_KINDS = {"openai", "cursor", "antigravity", "workbuddy", "muse"}

_snapshot_lock = threading.Lock()


def clone_default_config() -> dict:
    return json.loads(json.dumps(DEFAULT_RATIO_CONFIG))


def parse_cost_pct(value) -> float | None:
    if value in (None, ""):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("扣减比例必须是数字") from exc
    if num <= 0 or num > 100:
        raise ValueError("扣减比例需大于 0 且不超过 100")
    return round(num, 2)


def clean_plan_name(value) -> str:
    if not isinstance(value, str):
        return ""
    return value.strip()[:24]


def merge_ratio_config(raw: dict | None) -> dict:
    merged = clone_default_config()
    if not isinstance(raw, dict):
        return merged
    plans = raw.get("plans")
    if isinstance(plans, dict):
        for pid in merged["plans"]:
            if pid in plans:
                merged["plans"][pid] = clean_plan_name(plans.get(pid))
    providers = raw.get("providers")
    if not isinstance(providers, dict):
        return merged
    for provider_id, defaults in merged["providers"].items():
        incoming = providers.get(provider_id)
        if not isinstance(incoming, dict):
            continue
        for long_key in defaults:
            if long_key == "name" or long_key not in defaults:
                continue
            item = incoming.get(long_key)
            if item is None:
                defaults[long_key]["fullFiveHourCostPct"] = None
                continue
            if isinstance(item, (int, float, str)):
                defaults[long_key]["fullFiveHourCostPct"] = parse_cost_pct(item)
                continue
            if isinstance(item, dict) and "fullFiveHourCostPct" in item:
                defaults[long_key]["fullFiveHourCostPct"] = parse_cost_pct(item.get("fullFiveHourCostPct"))
    merged["keepalive"] = merge_keepalive(raw.get("keepalive") if isinstance(raw, dict) else None)
    return merged


def load_ratio_config() -> dict:
    with _config_lock:
        if not CONFIG_PATH.exists():
            data = clone_default_config()
            CONFIG_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            return data
        try:
            raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            return merge_ratio_config(raw)
        except (OSError, json.JSONDecodeError, ValueError):
            return clone_default_config()


def save_ratio_config(payload: dict) -> dict:
    current = load_ratio_config()
    if not isinstance(payload, dict):
        raise ValueError("配置格式不正确")
    plans = payload.get("plans")
    if isinstance(plans, dict):
        for pid in current["plans"]:
            if pid in plans:
                current["plans"][pid] = clean_plan_name(plans.get(pid))
    incoming = payload.get("providers")
    if not isinstance(incoming, dict):
        incoming = {}
    for provider_id, windows in incoming.items():
        if provider_id not in current["providers"] or not isinstance(windows, dict):
            continue
        for long_key, value in windows.items():
            if long_key not in current["providers"][provider_id]:
                continue
            if isinstance(value, dict):
                value = value.get("fullFiveHourCostPct")
            current["providers"][provider_id][long_key]["fullFiveHourCostPct"] = parse_cost_pct(value)
    if isinstance(payload.get("keepalive"), dict):
        current["keepalive"] = merge_keepalive(payload.get("keepalive"))
    write_config_file(current)
    return current


def write_config_file(data: dict) -> None:
    with _config_lock:
        tmp = CONFIG_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(CONFIG_PATH)


def save_keepalive_config(payload: dict) -> dict:
    current = load_ratio_config()
    if not isinstance(payload, dict):
        raise ValueError("保活配置格式不正确")
    incoming = payload.get("keepalive") if isinstance(payload.get("keepalive"), dict) else payload
    current["keepalive"] = merge_keepalive(incoming, strict=True)
    write_config_file(current)
    return current["keepalive"]


def plan_name(config: dict, provider_id: str) -> str | None:
    name = ((config.get("plans") or {}).get(provider_id)) or ""
    return name or None


def configured_cost(config: dict, provider_id: str, long_key: str) -> dict:
    item = ((config.get("providers") or {}).get(provider_id) or {}).get(long_key) or {}
    cost = item.get("fullFiveHourCostPct")
    try:
        cost = None if cost in (None, "") else parse_cost_pct(cost)
    except ValueError:
        cost = None
    return {
        "costPct": cost,
        "source": item.get("source") or "",
        "sourceUrl": item.get("sourceUrl") or "",
        "confidence": item.get("confidence") or "",
    }


def resolve_window_cost(provider_id: str, long_key: str, store: dict, config: dict) -> dict:
    configured = configured_cost(config, provider_id, long_key)
    if configured["costPct"] is not None:
        return {
            "costPct": configured["costPct"],
            "origin": "config",
            "samples": 0,
            "source": configured["source"],
            "sourceUrl": configured["sourceUrl"],
            "confidence": configured["confidence"],
        }
    learned = ((store.get("costs") or {}).get(provider_id) or {}).get(long_key) or {}
    learned_cost = learned.get("costPct")
    if learned_cost is not None and learned_cost > 0:
        return {
            "costPct": learned_cost,
            "origin": "learned",
            "samples": learned.get("samples") or 0,
            "source": "本机快照观察到的扣减",
            "sourceUrl": "",
            "confidence": "learned",
        }
    return {
        "costPct": None,
        "origin": None,
        "samples": learned.get("samples") or 0,
        "source": configured["source"],
        "sourceUrl": configured["sourceUrl"],
        "confidence": configured["confidence"],
    }


def load_snapshot_store() -> dict:
    if not SNAPSHOT_PATH.exists():
        return {"costs": {}, "snapshots": []}
    try:
        data = json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"costs": {}, "snapshots": []}
    data.setdefault("costs", {})
    data.setdefault("snapshots", [])
    return data


def save_snapshot_store(store: dict) -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    tmp = SNAPSHOT_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(store, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(SNAPSHOT_PATH)


def window_remain(quota: dict, key: str) -> float | None:
    for win in quota.get("windows") or []:
        if win.get("key") == key:
            return win.get("remainingPct")
    return None


def window_reset_ts(quota: dict, key: str) -> int | None:
    for win in quota.get("windows") or []:
        if win.get("key") == key:
            return win.get("resetTs")
    return None


def median(values: list[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2


def learn_window_cost(snapshots: list[dict], provider_id: str, long_key: str) -> dict:
    rows = [s for s in snapshots if s.get("provider") == provider_id]
    rows.sort(key=lambda s: s.get("ts") or 0)
    samples: list[float] = []
    for prev, cur in zip(rows, rows[1:]):
        five_prev = prev.get("five")
        five_cur = cur.get("five")
        long_prev = prev.get(long_key)
        long_cur = cur.get(long_key)
        if None in (five_prev, five_cur, long_prev, long_cur):
            continue
        # 5 小时窗口重置后剩余会回升，这种跳变不能拿来算扣减
        if five_cur > five_prev + 1:
            continue
        if long_cur > long_prev + 1:
            continue
        five_drop = five_prev - five_cur
        long_drop = long_prev - long_cur
        if five_drop < MIN_FIVE_DROP or long_drop <= 0:
            continue
        samples.append(long_drop / (five_drop / 100.0))
    cost = median(samples[-8:])
    return {
        "costPct": None if cost is None else round(cost, 2),
        "samples": len(samples),
    }


def record_quota_snapshots(quotas: dict[str, dict]) -> dict:
    now = int(time.time())
    with _snapshot_lock:
        store = load_snapshot_store()
        snapshots = store.get("snapshots") or []
        for provider_id, quota in quotas.items():
            if not quota.get("available"):
                continue
            snap = {
                "provider": provider_id,
                "ts": now,
                "five": window_remain(quota, "5h"),
                "week": window_remain(quota, "week"),
                "month": window_remain(quota, "month"),
                "fiveReset": window_reset_ts(quota, "5h"),
                "weekReset": window_reset_ts(quota, "week"),
                "monthReset": window_reset_ts(quota, "month"),
            }
            last = next((s for s in reversed(snapshots) if s.get("provider") == provider_id), None)
            changed = last is None or any(
                last.get(k) != snap.get(k) for k in ("five", "week", "month", "fiveReset", "weekReset", "monthReset")
            )
            if changed or (now - int(last.get("ts") or 0) >= 300):
                snapshots.append(snap)
        store["snapshots"] = snapshots[-SNAPSHOT_KEEP:]
        costs = store.get("costs") or {}
        for provider_id in quotas:
            provider_costs = costs.get(provider_id) or {}
            for long_key in ("week", "month"):
                learned = learn_window_cost(store["snapshots"], provider_id, long_key)
                if learned["costPct"] is not None:
                    provider_costs[long_key] = learned
                elif long_key not in provider_costs:
                    provider_costs[long_key] = learned
            costs[provider_id] = provider_costs
        store["costs"] = costs
        save_snapshot_store(store)
        return store


def slots_before_reset(reset_ts_value: int | None, five_reset_ts: int | None, five_remain: float | None) -> float | None:
    if not reset_ts_value:
        return None
    now = time.time()
    hours_left = max(0.0, (reset_ts_value - now) / 3600)
    # 当前 5 小时窗口若已开始，先算这一档还能用的比例，再加上后面完整窗口
    if five_reset_ts and five_remain is not None:
        current_hours = max(0.0, (five_reset_ts - now) / 3600)
        current_slot = min(1.0, max(0.0, five_remain / 100.0))
        later_hours = max(0.0, hours_left - current_hours)
        return round(current_slot + later_hours / 5.0, 2)
    return round(hours_left / 5.0, 2)


def cycle_forecast_item(win: dict, hours_to_reset: float | None, remain: float) -> dict:
    label = win.get("label") or "周期"
    return {
        "key": win.get("key"),
        "label": label,
        "remainingPct": remain,
        "resetAt": win.get("resetAt"),
        "resetInText": format_duration(hours_to_reset),
        "hoursToReset": None if hours_to_reset is None else round(hours_to_reset, 2),
        "costPct": None,
        "costOrigin": None,
        "costSource": "",
        "samples": 0,
        "windowsNeeded": None,
        "hoursNeeded": hours_to_reset,
        "hoursNeededText": format_duration(hours_to_reset),
        "slotsBeforeReset": None,
        "exhaustBeforeReset": remain <= 0,
        "status": "empty" if remain <= 0 else "cycle_remaining",
        "summary": (
            f"{label}额度已用完"
            if remain <= 0
            else (
                f"{label}还剩 {remain:.0f}%"
                + (f"，{format_duration(hours_to_reset)}后重置" if hours_to_reset is not None else "")
                + "。该套餐没有 5h 窗口，按当前周期剩余显示。"
            )
        ),
    }


def build_forecast(provider_id: str, quota: dict, store: dict, config: dict | None = None) -> dict:
    windows = {w["key"]: w for w in quota.get("windows") or []}
    five = windows.get("5h") or {}
    config = config or load_ratio_config()
    items = []
    for long_key, label in (("week", "每周"), ("month", "每月")):
        long_win = windows.get(long_key)
        if not long_win or long_win.get("remainingPct") is None:
            continue
        resolved = resolve_window_cost(provider_id, long_key, store, config)
        cost = resolved.get("costPct")
        remain = float(long_win["remainingPct"])
        # 官方已取消、接口仍返回满额、且未配置比例时，不拿这个窗口挡估算
        if cost is None and remain >= 99.5 and resolved.get("confidence") == "official_cancelled":
            continue
        reset_ts_value = long_win.get("resetTs")
        hours_to_reset = None
        if reset_ts_value:
            hours_to_reset = max(0.0, (reset_ts_value - time.time()) / 3600)
        if not five:
            items.append(cycle_forecast_item(long_win, hours_to_reset, remain))
            continue
        available_slots = slots_before_reset(reset_ts_value, five.get("resetTs"), five.get("remainingPct"))
        item = {
            "key": long_key,
            "label": label,
            "remainingPct": remain,
            "resetAt": long_win.get("resetAt"),
            "resetInText": format_duration(hours_to_reset),
            "hoursToReset": None if hours_to_reset is None else round(hours_to_reset, 2),
            "costPct": cost,
            "costOrigin": resolved.get("origin"),
            "costSource": resolved.get("source") or "",
            "samples": resolved.get("samples") or 0,
            "windowsNeeded": None,
            "hoursNeeded": None,
            "hoursNeededText": None,
            "slotsBeforeReset": available_slots,
            "exhaustBeforeReset": None,
            "status": "need_ratio",
            "summary": "",
        }
        origin_text = "按配置" if resolved.get("origin") == "config" else "按本机观察"
        if remain <= 0:
            item["status"] = "empty"
            item["windowsNeeded"] = 0
            item["hoursNeeded"] = 0
            item["hoursNeededText"] = "已用完"
            item["exhaustBeforeReset"] = True
            item["summary"] = f"{label}额度已用完"
        elif cost is None or cost <= 0:
            item["summary"] = (
                f"{label}还剩 {remain:.0f}%"
                + (f"，{item['resetInText']}后重置" if item["resetInText"] != "—" else "")
                + "。还没配置用完一轮 5h 会扣多少"
                + label
                + "额度，暂时算不出还要多久用完。"
            )
        else:
            windows_needed = remain / cost
            hours_needed = windows_needed * 5
            item["windowsNeeded"] = round(windows_needed, 2)
            item["hoursNeeded"] = round(hours_needed, 2)
            item["hoursNeededText"] = format_duration(hours_needed)
            cost_text = f"{cost:.1f}".rstrip("0").rstrip(".")
            if hours_to_reset is None:
                item["status"] = "unknown_reset"
                item["summary"] = (
                    f"{label}还剩 {remain:.0f}%，按最快速度要 {item['hoursNeededText']} 才能用完。"
                    f"{origin_text}，用完一轮 5h 扣{label} {cost_text}%。"
                )
            else:
                exhaust = hours_needed <= hours_to_reset + 0.05
                item["exhaustBeforeReset"] = exhaust
                item["status"] = "exhaust_before_reset" if exhaust else "lasts_until_reset"
                if exhaust:
                    item["summary"] = (
                        f"{label}还剩 {remain:.0f}%，按最快速度要 {item['hoursNeededText']} 才能用完。"
                        f"{label} {item['resetInText']}后重置，重置前能用完。"
                    )
                else:
                    item["summary"] = (
                        f"{label}还剩 {remain:.0f}%，按最快速度要 {item['hoursNeededText']} 才能用完，"
                        f"但 {item['resetInText']}后就重置，剩下的会浪费。"
                    )
        items.append(item)

    if not five:
        for extra_key in ("auto", "api", "cycle"):
            extra = windows.get(extra_key)
            if not extra or extra.get("remainingPct") is None:
                continue
            extra_remain = float(extra["remainingPct"])
            extra_reset = extra.get("resetTs")
            extra_hours = None
            if extra_reset:
                extra_hours = max(0.0, (extra_reset - time.time()) / 3600)
            items.append(cycle_forecast_item(extra, extra_hours, extra_remain))

    binding = None
    waste = [x for x in items if x.get("status") == "lasts_until_reset"]
    empty_items = [x for x in items if x.get("status") == "empty"]
    computable = [x for x in items if x.get("windowsNeeded") is not None]
    cycle_items = [x for x in items if x.get("status") == "cycle_remaining"]
    remaining_cycle = [x for x in cycle_items if (x.get("remainingPct") or 0) > 0]
    if waste:
        binding = max(
            waste,
            key=lambda x: (x.get("hoursNeeded") or 0) - (x.get("hoursToReset") or 0),
        )
    elif computable:
        binding = min(
            computable,
            key=lambda x: (
                (x.get("hoursToReset") or 10**9) - (x.get("hoursNeeded") or 0),
                x.get("hoursNeeded") or 0,
            ),
        )
    elif remaining_cycle:
        binding = min(remaining_cycle, key=lambda x: x.get("remainingPct") if x.get("remainingPct") is not None else 999)
    elif empty_items:
        binding = min(empty_items, key=lambda x: x.get("remainingPct") if x.get("remainingPct") is not None else 999)
    elif cycle_items:
        binding = min(cycle_items, key=lambda x: x.get("remainingPct") if x.get("remainingPct") is not None else 999)
    elif items:
        binding = min(items, key=lambda x: x.get("remainingPct") if x.get("remainingPct") is not None else 999)
    headline = binding["summary"] if binding else "暂无可用的周/月额度窗口"
    return {"items": items, "binding": binding, "headline": headline}


def build_antigravity_forecast(quota: dict, config: dict) -> dict:
    windows = {w["key"]: w for w in quota.get("windows") or []}
    items = []
    pools = (
        ("gemini", "Gemini", "geminiWeek"),
        ("third", "Claude/GPT", "thirdWeek"),
    )
    for prefix, label, config_key in pools:
        week = windows.get(f"{prefix}_week")
        five = windows.get(f"{prefix}_5h") or {}
        if not week or week.get("remainingPct") is None:
            continue
        remain = float(week["remainingPct"])
        reset_ts_value = week.get("resetTs")
        hours_to_reset = None
        if reset_ts_value:
            hours_to_reset = max(0.0, (reset_ts_value - time.time()) / 3600)
        resolved = configured_cost(config, "antigravity", config_key)
        cost = resolved.get("costPct")
        item = {
            "key": f"{prefix}_week",
            "label": f"{label} 每周",
            "remainingPct": remain,
            "resetAt": week.get("resetAt"),
            "resetInText": format_duration(hours_to_reset),
            "hoursToReset": None if hours_to_reset is None else round(hours_to_reset, 2),
            "costPct": cost,
            "costOrigin": "config" if cost is not None else None,
            "costSource": resolved.get("source") or "",
            "samples": 0,
            "windowsNeeded": None,
            "hoursNeeded": None,
            "hoursNeededText": None,
            "slotsBeforeReset": None,
            "exhaustBeforeReset": None,
            "status": "need_ratio",
            "summary": "",
        }
        if remain <= 0:
            item["status"] = "empty"
            item["windowsNeeded"] = 0
            item["hoursNeeded"] = 0
            item["hoursNeededText"] = "已用完"
            item["exhaustBeforeReset"] = True
            item["summary"] = f"{label} 每周额度已用完"
        elif cost is None or cost <= 0:
            item["summary"] = (
                f"{label} 每周还剩 {remain:.0f}%"
                + (f"，{item['resetInText']}后重置" if item["resetInText"] != "—" else "")
                + "。还没配置用完一轮 5h 会扣多少每周额度，暂时算不出还要多久用完。"
            )
        else:
            windows_needed = remain / cost
            hours_needed = windows_needed * 5
            item["windowsNeeded"] = round(windows_needed, 2)
            item["hoursNeeded"] = round(hours_needed, 2)
            item["hoursNeededText"] = format_duration(hours_needed)
            available_slots = slots_before_reset(reset_ts_value, five.get("resetTs"), five.get("remainingPct"))
            item["slotsBeforeReset"] = available_slots
            if hours_to_reset is None:
                item["status"] = "unknown_reset"
                item["summary"] = f"{label} 每周还剩 {remain:.0f}%，按最快速度要 {item['hoursNeededText']} 才能用完。"
            else:
                exhaust = hours_needed <= hours_to_reset + 0.05
                item["exhaustBeforeReset"] = exhaust
                item["status"] = "exhaust_before_reset" if exhaust else "lasts_until_reset"
                if exhaust:
                    item["summary"] = (
                        f"{label} 每周还剩 {remain:.0f}%，按最快速度要 {item['hoursNeededText']} 才能用完。"
                        f"{item['resetInText']}后重置，重置前能用完。"
                    )
                else:
                    item["summary"] = (
                        f"{label} 每周还剩 {remain:.0f}%，按最快速度要 {item['hoursNeededText']} 才能用完，"
                        f"但 {item['resetInText']}后就重置，剩下的会浪费。"
                    )
        items.append(item)

    binding = None
    active = [x for x in items if (x.get("remainingPct") or 0) < 99.5]
    pool = active or items
    waste = [x for x in pool if x.get("status") == "lasts_until_reset"]
    empty_items = [x for x in pool if x.get("status") == "empty"]
    computable = [x for x in pool if x.get("windowsNeeded") is not None]
    if waste:
        binding = max(waste, key=lambda x: x.get("remainingPct") or 0)
    elif computable:
        binding = min(computable, key=lambda x: x["windowsNeeded"])
    elif empty_items:
        binding = empty_items[0]
    elif pool:
        binding = min(pool, key=lambda x: x.get("remainingPct") if x.get("remainingPct") is not None else 999)
    headline = binding["summary"] if binding else "暂无可用的 Antigravity 额度窗口"
    return {"items": items, "binding": binding, "headline": headline}


def clone_quota(quota: dict | None) -> dict:
    if not quota:
        return {"available": False, "windows": [], "error": "暂无套餐剩余"}
    return {
        "available": bool(quota.get("available")),
        "windows": [dict(w) for w in quota.get("windows") or []],
        "plan": quota.get("plan"),
        "error": quota.get("error"),
    }


def window_by_key(quota: dict | None, key: str) -> dict | None:
    for win in (quota or {}).get("windows") or []:
        if win.get("key") == key:
            return dict(win)
    return None


def pick_forecast_binding(items: list[dict]) -> dict | None:
    if not items:
        return None
    empty_items = [x for x in items if x.get("status") == "empty"]
    waste = [x for x in items if x.get("status") == "lasts_until_reset"]
    computable = [x for x in items if x.get("windowsNeeded") is not None]
    remaining_cycle = [
        x for x in items if x.get("status") == "cycle_remaining" and (x.get("remainingPct") or 0) > 0
    ]
    if empty_items:
        return min(empty_items, key=lambda x: x.get("remainingPct") if x.get("remainingPct") is not None else 999)
    if waste:
        return max(
            waste,
            key=lambda x: (x.get("hoursNeeded") or 0) - (x.get("hoursToReset") or 0),
        )
    if computable:
        return min(
            computable,
            key=lambda x: (
                (x.get("hoursToReset") or 10**9) - (x.get("hoursNeeded") or 0),
                x.get("hoursNeeded") or 0,
            ),
        )
    if remaining_cycle:
        return min(remaining_cycle, key=lambda x: x.get("remainingPct") if x.get("remainingPct") is not None else 999)
    return min(items, key=lambda x: x.get("remainingPct") if x.get("remainingPct") is not None else 999)


def build_claude_forecast(quota: dict, config: dict) -> dict:
    windows = {w["key"]: w for w in quota.get("windows") or []}
    items = []
    third_quota = {
        "available": True,
        "windows": [w for w in quota.get("windows") or [] if str(w.get("key") or "").startswith("third_")],
    }
    if third_quota["windows"]:
        items.extend(build_antigravity_forecast(third_quota, config).get("items") or [])
    api = windows.get("cursor_api")
    if api and api.get("remainingPct") is not None:
        remain = float(api["remainingPct"])
        reset_ts_value = api.get("resetTs")
        hours_to_reset = None
        if reset_ts_value:
            hours_to_reset = max(0.0, (reset_ts_value - time.time()) / 3600)
        items.append(cycle_forecast_item(api, hours_to_reset, remain))
    binding = pick_forecast_binding(items)
    headline = binding["summary"] if binding else "暂无可用的 Claude 额度窗口"
    return {"items": items, "binding": binding, "headline": headline}


def apply_claude_rollup(usage: dict, quotas: dict[str, dict], store: dict, config: dict) -> None:
    providers = {p["id"]: p for p in usage["providers"]}
    claude = providers.get("claude")
    cursor = providers.get("cursor")
    antigravity = providers.get("antigravity")
    if not claude:
        return

    cursor_quota = clone_quota(quotas.get("cursor"))
    agy_quota = clone_quota(quotas.get("antigravity"))
    official_quota = clone_quota(quotas.get("claude") or claude.get("quota"))
    api_win = window_by_key(cursor_quota, "api")
    third_windows = [w for w in agy_quota.get("windows") or [] if str(w.get("key") or "").startswith("third_")]
    gemini_windows = [w for w in agy_quota.get("windows") or [] if str(w.get("key") or "").startswith("gemini_")]
    cursor_main = [w for w in cursor_quota.get("windows") or [] if w.get("key") != "api"]

    claude_windows = []
    if api_win:
        api_win["key"] = "cursor_api"
        api_win["label"] = "API"
        claude_windows.append(api_win)
    claude_windows.extend(third_windows)
    if official_quota.get("available"):
        claude_windows.extend(official_quota.get("windows") or [])

    claude_quota = {
        "available": bool(claude_windows),
        "windows": claude_windows,
        "plan": plan_name(config, "claude"),
        "error": None if claude_windows else "暂无套餐剩余",
    }
    claude["quota"] = claude_quota
    claude["hasQuota"] = bool(claude_windows)
    claude["forecast"] = build_claude_forecast(claude_quota, config) if claude_windows else None

    parts = claude.get("claudeParts") or {}
    details = []
    if api_win:
        details.append(
            {
                "id": "cursor",
                "name": "Cursor",
                "label": "API",
                "remainingPct": api_win.get("remainingPct"),
                "resetAt": api_win.get("resetAt"),
                "tokens": parts.get("cursorTokens") or 0,
            }
        )
    for win in third_windows:
        details.append(
            {
                "id": "antigravity",
                "name": "Antigravity",
                "label": "5时" if "5h" in str(win.get("key")) else "周",
                "remainingPct": win.get("remainingPct"),
                "resetAt": win.get("resetAt"),
                "tokens": parts.get("antigravityTokens") or 0,
            }
        )
    details.append(
        {
            "id": "claude",
            "name": "官方",
            "label": "官方",
            "remainingPct": None,
            "resetAt": None,
            "tokens": parts.get("officialTokens") or 0,
            "note": None if official_quota.get("available") else "无套餐",
        }
    )
    claude["details"] = details

    if cursor and cursor_quota.get("available"):
        cursor_quota["windows"] = cursor_main
        cursor["quota"] = cursor_quota
        cursor["forecast"] = build_forecast("cursor", cursor_quota, store, config) if cursor_main else None
    if antigravity and agy_quota.get("available"):
        agy_quota["windows"] = gemini_windows
        antigravity["quota"] = agy_quota
        antigravity["forecast"] = (
            build_antigravity_forecast(agy_quota, config) if gemini_windows else None
        )


def fetch_quotas() -> dict[str, dict]:
    now = time.time()
    with _quota_lock:
        if _quota_cache["data"] is not None and now - _quota_cache["at"] < QUOTA_TTL_SEC:
            return _quota_cache["data"]

    secrets = load_provider_secrets()
    result: dict[str, dict] = {}

    def run(group_id: str, kind: str):
        secret = secrets.get(group_id)
        if kind not in LOCAL_QUOTA_KINDS and not secret:
            return group_id, {
                "available": False,
                "windows": [],
                "error": "本机未找到该供应商密钥",
            }
        try:
            return group_id, QUOTA_FUNCS[kind](secret or {})
        except FileNotFoundError as exc:
            return group_id, {
                "available": False,
                "windows": [],
                "error": str(exc),
            }
        except urllib.error.HTTPError as exc:
            return group_id, {
                "available": False,
                "windows": [],
                "error": f"额度查询失败（HTTP {exc.code}）",
            }
        except Exception:
            return group_id, {
                "available": False,
                "windows": [],
                "error": "额度查询失败",
            }

    jobs = []
    with ThreadPoolExecutor(max_workers=8) as pool:
        for group in PROVIDER_GROUPS:
            if group["quota"]:
                jobs.append(pool.submit(run, group["id"], group["quota"]))
        for fut in as_completed(jobs):
            group_id, payload = fut.result()
            result[group_id] = payload

    record_quota_snapshots(result)
    with _quota_lock:
        _quota_cache["at"] = time.time()
        _quota_cache["data"] = result
    return result


def empty_usage() -> dict:
    return {
        "requests": 0,
        "success": 0,
        "fail": 0,
        "tokens": 0,
        "costUsd": 0.0,
        "apps": {},
    }


def is_claude_model(model: str) -> bool:
    return "claude" in str(model or "").lower()


def empty_split() -> dict:
    return {"requests": 0, "success": 0, "tokens": 0, "costUsd": 0.0}


def split_claude_usage(start: int) -> dict[str, dict]:
    result = {"cursor": empty_split(), "antigravity": empty_split()}
    mapping = {"cursor-desktop": "cursor", "_agy_session": "antigravity"}
    if not DB_PATH.exists():
        return result
    with connect_db() as con:
        rows = con.execute(
            """
            SELECT provider_id, model,
                   COUNT(*) AS requests,
                   SUM(CASE WHEN status_code BETWEEN 200 AND 299 THEN 1 ELSE 0 END) AS success,
                   SUM(COALESCE(input_tokens,0) + COALESCE(output_tokens,0)) AS tokens,
                   SUM(CAST(total_cost_usd AS REAL)) AS cost
            FROM proxy_request_logs
            WHERE created_at >= ?
              AND app_type NOT IN ('openclaw')
              AND provider_id IN ('cursor-desktop', '_agy_session')
            GROUP BY provider_id, model
            """,
            (start,),
        ).fetchall()
    for row in rows:
        if not is_claude_model(row["model"]):
            continue
        bucket = result[mapping[row["provider_id"]]]
        bucket["requests"] += int(row["requests"] or 0)
        bucket["success"] += int(row["success"] or 0)
        bucket["tokens"] += int(row["tokens"] or 0)
        bucket["costUsd"] += float(row["cost"] or 0)
    return result


def move_usage(src: dict, dest: dict, part: dict) -> None:
    dest["requests"] += part["requests"]
    dest["success"] += part["success"]
    dest["tokens"] += part["tokens"]
    dest["costUsd"] += part["costUsd"]
    src["requests"] = max(0, src["requests"] - part["requests"])
    src["success"] = max(0, src["success"] - part["success"])
    src["tokens"] = max(0, src["tokens"] - part["tokens"])
    src["costUsd"] = max(0.0, src["costUsd"] - part["costUsd"])


def collect_usage(range_key: str) -> dict:
    start, label = range_start(range_key)
    grouped = {g["id"]: empty_usage() for g in PROVIDER_GROUPS}
    unknown: dict[str, dict] = {}
    rows = []

    if DB_PATH.exists():
        with connect_db() as con:
            rows = con.execute(
                """
            SELECT app_type, provider_id,
                   COUNT(*) AS requests,
                   SUM(CASE WHEN status_code BETWEEN 200 AND 299 THEN 1 ELSE 0 END) AS success,
                   SUM(COALESCE(input_tokens,0) + COALESCE(output_tokens,0)) AS tokens,
                   SUM(CAST(total_cost_usd AS REAL)) AS cost
            FROM proxy_request_logs
            WHERE created_at >= ?
              AND app_type NOT IN ('openclaw')
              AND provider_id NOT IN ('zai', 'zhipu-glm-openclaw')
            GROUP BY app_type, provider_id
            """,
                (start,),
            ).fetchall()

    for row in rows:
        if row["app_type"] in EXCLUDED_APP_TYPES or row["provider_id"] in EXCLUDED_PROVIDER_IDS:
            continue
        group_id = ID_TO_GROUP.get(row["provider_id"])
        bucket = grouped.get(group_id) if group_id else None
        if bucket is None:
            group_id = f"other:{row['provider_id']}"
            bucket = unknown.setdefault(group_id, empty_usage())
            bucket["name"] = row["provider_id"]
        bucket["requests"] += int(row["requests"] or 0)
        bucket["success"] += int(row["success"] or 0)
        bucket["tokens"] += int(row["tokens"] or 0)
        bucket["costUsd"] += float(row["cost"] or 0)
        app_name = row["app_type"]
        app_bucket = bucket["apps"].setdefault(app_name, {"requests": 0, "success": 0})
        app_bucket["requests"] += int(row["requests"] or 0)
        app_bucket["success"] += int(row["success"] or 0)

    claude_parts = split_claude_usage(start)
    official_tokens = grouped["claude"]["tokens"]
    official_requests = grouped["claude"]["requests"]
    move_usage(grouped["cursor"], grouped["claude"], claude_parts["cursor"])
    move_usage(grouped["antigravity"], grouped["claude"], claude_parts["antigravity"])

    providers = []
    for group in PROVIDER_GROUPS:
        item = grouped[group["id"]]
        fail = item["requests"] - item["success"]
        rate = (item["success"] / item["requests"]) if item["requests"] else None
        providers.append(
            {
                "id": group["id"],
                "name": group["name"],
                "requests": item["requests"],
                "success": item["success"],
                "fail": fail,
                "successRate": None if rate is None else round(rate * 100, 1),
                "tokens": item["tokens"],
                "costUsd": round(item["costUsd"], 2),
                "apps": item["apps"],
                "hasQuota": bool(group["quota"]),
            }
        )
        if group["id"] == "claude":
            providers[-1]["claudeParts"] = {
                "officialTokens": official_tokens,
                "officialRequests": official_requests,
                "cursorTokens": claude_parts["cursor"]["tokens"],
                "cursorRequests": claude_parts["cursor"]["requests"],
                "antigravityTokens": claude_parts["antigravity"]["tokens"],
                "antigravityRequests": claude_parts["antigravity"]["requests"],
            }
    for group_id, item in unknown.items():
        fail = item["requests"] - item["success"]
        rate = (item["success"] / item["requests"]) if item["requests"] else None
        providers.append(
            {
                "id": group_id,
                "name": item.get("name") or group_id,
                "requests": item["requests"],
                "success": item["success"],
                "fail": fail,
                "successRate": None if rate is None else round(rate * 100, 1),
                "tokens": item["tokens"],
                "costUsd": round(item["costUsd"], 2),
                "apps": item["apps"],
                "hasQuota": False,
            }
        )

    totals = {
        "requests": sum(p["requests"] for p in providers),
        "success": sum(p["success"] for p in providers),
        "tokens": sum(p["tokens"] for p in providers),
        "costUsd": round(sum(p["costUsd"] for p in providers), 2),
    }
    totals["fail"] = totals["requests"] - totals["success"]
    totals["successRate"] = (
        None
        if totals["requests"] == 0
        else round(totals["success"] / totals["requests"] * 100, 1)
    )
    return {"range": range_key, "rangeLabel": label, "start": start, "totals": totals, "providers": providers}


def window_map(quota: dict | None) -> dict[str, dict]:
    if not quota:
        return {}
    return {w["key"]: w for w in quota.get("windows") or []}


def build_advice(usage: dict, quotas: dict[str, dict]) -> list[dict]:
    advice: list[dict] = []
    providers = usage["providers"]
    totals = usage["totals"]
    label = usage["rangeLabel"]

    for p in providers:
        forecast = p.get("forecast") or {}
        binding = forecast.get("binding") or {}
        hours_needed = binding.get("hoursNeeded")
        hours_to_reset = binding.get("hoursToReset")
        slack = None
        if hours_needed is not None and hours_to_reset is not None:
            slack = hours_to_reset - hours_needed
        quota_now = quotas.get(p["id"]) or p.get("quota") or {}
        five_empty = next(
            (
                w
                for w in quota_now.get("windows") or []
                if "5h" in str(w.get("key") or "")
                and w.get("remainingPct") is not None
                and w.get("remainingPct") <= 0
            ),
            None,
        )
        if five_empty:
            advice.append(
                {
                    "level": "danger",
                    "rank": 3,
                    "urgency": 0,
                    "providerId": p["id"],
                    "providerName": p["name"],
                    "title": "5h 已用完，暂不可用",
                    "detail": f"{five_empty.get('resetAt') or '重置'}后恢复",
                }
            )
        elif binding.get("status") == "lasts_until_reset":
            advice.append(
                {
                    "level": "warn",
                    "rank": 0,
                    "urgency": abs(slack) if slack is not None else 0,
                    "providerId": p["id"],
                    "providerName": p["name"],
                    "title": f"{binding.get('hoursNeededText')}用完，{binding.get('resetInText')}后重置，浪费",
                    "detail": binding.get("summary") or "",
                }
            )
        elif binding.get("status") == "exhaust_before_reset":
            advice.append(
                {
                    "level": "ok",
                    "rank": 1,
                    "urgency": -(slack if slack is not None else 10**9),
                    "providerId": p["id"],
                    "providerName": p["name"],
                    "title": f"{binding.get('hoursNeededText')}用完，{binding.get('resetInText')}后重置",
                    "detail": binding.get("summary") or "",
                }
            )
        elif binding.get("status") in {"need_sample", "need_ratio", "unknown_reset"}:
            advice.append(
                {
                    "level": "info",
                    "rank": 2,
                    "urgency": 0,
                    "providerId": p["id"],
                    "providerName": p["name"],
                    "title": "暂无法判断",
                    "detail": binding.get("summary") or "",
                }
            )
        elif binding.get("status") == "empty":
            advice.append(
                {
                    "level": "danger",
                    "rank": 3,
                    "urgency": 0,
                    "providerId": p["id"],
                    "providerName": p["name"],
                    "title": f"{binding.get('label')}已用完",
                    "detail": binding.get("summary") or "",
                }
            )
        elif binding.get("status") == "cycle_remaining":
            level = "warn" if (binding.get("remainingPct") or 0) <= 35 else "info"
            advice.append(
                {
                    "level": level,
                    "rank": 1,
                    "urgency": -(hours_to_reset if hours_to_reset is not None else 10**9),
                    "providerId": p["id"],
                    "providerName": p["name"],
                    "title": f"剩 {binding.get('remainingPct'):.0f}%，{binding.get('resetInText')}后重置",
                    "detail": binding.get("summary") or "",
                }
            )

        quota = quotas.get(p["id"]) or p.get("quota") or {}
        if quota.get("error") and p.get("hasQuota"):
            advice.append(
                {
                    "level": "warn",
                    "rank": 3,
                    "urgency": 0,
                    "providerId": p["id"],
                    "providerName": p["name"],
                    "title": "额度未取到",
                    "detail": quota["error"],
                }
            )

    if not advice:
        advice.append(
            {
                "level": "ok",
                "rank": 4,
                "urgency": 0,
                "title": "暂无待处理额度",
                "detail": "",
            }
        )

    advice.sort(key=lambda x: (x.get("rank", 9), -(x.get("urgency") or 0)))
    seen = set()
    unique = []
    for item in advice:
        key = (item.get("providerId") or "", item["title"])
        if key in seen:
            continue
        seen.add(key)
        unique.append(
            {
                "level": item["level"],
                "title": item["title"],
                "detail": item["detail"],
                "providerId": item.get("providerId") or "",
                "providerName": item.get("providerName") or "",
            }
        )
    return unique[:8]


def format_tokens(n: int) -> str:
    if n >= 100_000_000:
        return f"{n / 100_000_000:.2f} 亿"
    if n >= 10_000:
        return f"{n / 10_000:.1f} 万"
    return str(n)


# ── aihot.news：重置监控（个人本地面板，按站方要求限速缓存）────────────────
AIHOT_BASE = "https://aihot.news"
AIHOT_RESET_FEEDS = ("codex", "antigravity", "claude", "minimax")
AIHOT_RESET_TTL = 600
_aihot_lock = threading.Lock()
_aihot_cache = {"resets": {}}


def aihot_get(url: str, timeout: int = 10) -> str:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "aihot-api/2.0.0",
            "Accept": "application/json, text/markdown",
            "Accept-Encoding": "gzip",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
        if (resp.headers.get("Content-Encoding") or "").lower() == "gzip":
            raw = gzip.decompress(raw)
        return raw.decode("utf-8")


def simplify_reset_event(event: dict) -> dict:
    presentation = event.get("presentation") or {}
    schedule = event.get("schedule") or {}
    estimate = event.get("estimate") or {}
    return {
        "label": event.get("displayLabel") or "",
        "status": event.get("status") or "",
        "phase": presentation.get("phase") or "",
        "expired": bool(presentation.get("expired")),
        "scheduleLabel": schedule.get("label") or estimate.get("label") or "",
        "occurredOn": event.get("occurredOn") or "",
        "url": event.get("url") or "",
    }


def aihot_resets() -> dict:
    now = time.time()
    result: dict[str, dict] = {}
    stale = []
    with _aihot_lock:
        cached = _aihot_cache["resets"]
        for feed in AIHOT_RESET_FEEDS:
            entry = cached.get(feed)
            if entry and now - entry["at"] < AIHOT_RESET_TTL:
                result[feed] = entry["data"]
            else:
                stale.append(feed)

    def fetch(feed: str):
        try:
            doc = json.loads(aihot_get(f"{AIHOT_BASE}/api/v1/{feed}-resets/recent"))
            events = [simplify_reset_event(e) for e in (doc.get("events") or [])][:3]
            return feed, {
                "available": True,
                "events": events,
                "checkedAt": doc.get("checkedAt") or "",
                "error": None,
            }
        except Exception:
            return feed, {"available": False, "events": [], "error": "重置监控暂时取不到"}

    if stale:
        with ThreadPoolExecutor(max_workers=len(stale)) as pool:
            for feed, data in pool.map(fetch, stale):
                result[feed] = data
                with _aihot_lock:
                    _aihot_cache["resets"][feed] = {"at": time.time(), "data": data}
    return result


def aihot_overview() -> dict:
    try:
        resets = aihot_resets()
    except Exception:
        resets = {}
    return {"resets": resets}


def overview(range_key: str) -> dict:
    if range_key not in {"today", "7d", "30d"}:
        range_key = "7d"
    usage = collect_usage(range_key)
    quotas = fetch_quotas()
    store = load_snapshot_store()
    config = load_ratio_config()
    for p in usage["providers"]:
        quota = quotas.get(p["id"])
        if quota:
            if not quota.get("plan"):
                quota["plan"] = plan_name(config, p["id"])
            p["quota"] = quota
            if quota.get("available"):
                if p["id"] == "antigravity":
                    p["forecast"] = build_antigravity_forecast(quota, config)
                else:
                    p["forecast"] = build_forecast(p["id"], quota, store, config)
            else:
                p["forecast"] = None
        elif p["hasQuota"]:
            p["quota"] = {"available": False, "windows": [], "error": "尚未查询"}
            p["forecast"] = None
        else:
            p["quota"] = {
                "available": False,
                "windows": [],
                "error": "暂无套餐剩余",
            }
            p["forecast"] = None
    apply_claude_rollup(usage, quotas, store, config)
    usage["advice"] = build_advice(usage, quotas)
    usage["generatedAt"] = local_now().strftime("%Y-%m-%d %H:%M:%S")
    usage["excluded"] = ["OpenClaw"]
    usage["source"] = "本机登录与供应商套餐接口"
    usage["projectHint"] = (
        "本项目主要提供前端和思路。请本地 AI 先按当前电脑自测功能是否正常；"
        "读不到额度时，按本机实际软件或登录方式补读取。"
    )
    usage["secretSources"] = sources.secret_source_summary()
    usage["ratioConfig"] = config
    usage["aihot"] = aihot_overview()
    usage["keepalive"] = keepalive_overview(config, quotas)
    return usage


KEEPALIVE_STATE_PATH = DATA / "keepalive-state.json"
KEEPALIVE_TICK_SEC = 45
KEEPALIVE_COOLDOWN_SEC = 10 * 60
KEEPALIVE_WINDOW_MIN = 5 * 60
DAY_MIN = 24 * 60
MODEL_RE = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")
CODEX_BIN_CANDIDATES = local_os.codex_bin_candidates()
_keepalive_lock = threading.Lock()
_keepalive_runtime = {"phase": "off", "pinging": False, "updatedAt": ""}
_gemini_model_cache = {"at": 0.0, "data": []}


def default_keepalive() -> dict:
    return json.loads(json.dumps(DEFAULT_RATIO_CONFIG["keepalive"]))


def parse_hhmm(value, field: str) -> int:
    text = str(value or "").strip()
    match = re.fullmatch(r"(\d{1,2}):(\d{2})", text)
    if not match:
        raise ValueError(f"{field}请填 时:分，例如 06:00")
    hour = int(match.group(1))
    minute = int(match.group(2))
    if hour > 23 or minute > 59:
        raise ValueError(f"{field}超出一天范围")
    return hour * 60 + minute


def format_hhmm(total_min: int) -> str:
    total_min %= DAY_MIN
    return f"{total_min // 60:02d}:{total_min % 60:02d}"


def parse_reserve_hours(value) -> float:
    try:
        num = float(value)
    except (TypeError, ValueError):
        raise ValueError("上班保留小时请填 0 到 4.5")
    if num < 0 or num > 4.5:
        raise ValueError("上班保留小时请填 0 到 4.5")
    return round(num * 2) / 2


def clean_model_name(value, fallback: str) -> str:
    text = str(value or "").strip() or fallback
    if not MODEL_RE.fullmatch(text):
        raise ValueError("模型名只能包含字母、数字、点、下划线和短横线")
    return text


def merge_keepalive(raw, strict: bool = False) -> dict:
    merged = default_keepalive()
    if not isinstance(raw, dict):
        if strict:
            raise ValueError("保活配置格式不正确")
        return merged
    try:
        if "enabled" in raw:
            merged["enabled"] = bool(raw.get("enabled"))
        mode = str(raw.get("mode") or merged["mode"]).strip()
        if mode not in {"chain", "once"}:
            raise ValueError("模式只能是结束立刻开下一轮，或只开第一轮")
        merged["mode"] = mode
        for key, label in (("firstStart", "第一轮开始"), ("stopAt", "停止时间"), ("workStart", "上班时间")):
            if key in raw or strict:
                parse_hhmm(raw.get(key, merged[key]), label)
                merged[key] = format_hhmm(parse_hhmm(raw.get(key, merged[key]), label))
        if "reserveHours" in raw or strict:
            merged["reserveHours"] = parse_reserve_hours(raw.get("reserveHours", merged["reserveHours"]))
        for key, label, prefix in (("gpt", "GPT", ""), ("gemini", "Gemini", "gemini")):
            item = raw.get(key)
            if item is None:
                continue
            if not isinstance(item, dict):
                raise ValueError(f"{label}配置不正确")
            if "enabled" in item:
                merged[key]["enabled"] = bool(item.get("enabled"))
            if "model" in item or strict:
                model = clean_model_name(item.get("model", merged[key]["model"]), merged[key]["model"])
                if prefix and not model.lower().startswith(prefix) and not model.startswith("MODEL_"):
                    raise ValueError("Gemini 保活只能选 Gemini 模型")
                merged[key]["model"] = model
        if parse_hhmm(merged["firstStart"], "第一轮开始") == parse_hhmm(merged["stopAt"], "停止时间"):
            raise ValueError("第一轮开始和停止时间不能相同")
        if merged["enabled"] and not (merged["gpt"]["enabled"] or merged["gemini"]["enabled"]):
            raise ValueError("打开保活时至少勾选 GPT 或 Gemini")
    except ValueError:
        if strict:
            raise
        return default_keepalive()
    return merged


def in_active_hours(now_min: int, first_min: int, stop_min: int) -> bool:
    if first_min < stop_min:
        return first_min <= now_min < stop_min
    return now_min >= first_min or now_min < stop_min


def minute_in_span(minute: int, start_min: int, duration_min: int) -> bool:
    elapsed = (minute - start_min) % DAY_MIN
    return elapsed < duration_min


def suggested_first_start(work_start: str, reserve_hours: float) -> str:
    work_min = parse_hhmm(work_start, "上班时间")
    reserve_min = int(round(parse_reserve_hours(reserve_hours) * 60))
    start = (work_min - (KEEPALIVE_WINDOW_MIN - reserve_min)) % DAY_MIN
    return format_hhmm(start)


def simulate_keepalive(cfg: dict | None = None) -> dict:
    keepalive = merge_keepalive(cfg or default_keepalive())
    first_min = parse_hhmm(keepalive["firstStart"], "第一轮开始")
    stop_min = parse_hhmm(keepalive["stopAt"], "停止时间")
    work_min = parse_hhmm(keepalive["workStart"], "上班时间")
    windows = []
    start = first_min
    elapsed = 0
    limit = 1 if keepalive["mode"] == "once" else 12
    for _ in range(limit):
        end = start + KEEPALIVE_WINDOW_MIN
        windows.append(
            {
                "start": format_hhmm(start),
                "end": format_hhmm(end),
                "startMin": start,
                "endMin": end % DAY_MIN,
                "durationMin": KEEPALIVE_WINDOW_MIN,
                "wraps": end > DAY_MIN,
            }
        )
        if keepalive["mode"] == "once":
            break
        elapsed += KEEPALIVE_WINDOW_MIN
        nxt = end % DAY_MIN
        if elapsed >= DAY_MIN or nxt == first_min or not in_active_hours(nxt, first_min, stop_min):
            break
        start = nxt
    work_remain = 0.0
    covering = None
    for item in windows:
        if minute_in_span(work_min, item["startMin"], item["durationMin"]):
            elapsed = (work_min - item["startMin"]) % DAY_MIN
            work_remain = round((item["durationMin"] - elapsed) / 60, 2)
            covering = item
            break
    refreshes = [item["end"] for item in windows]
    last_end = windows[-1]["end"] if windows else keepalive["stopAt"]
    stop_aligned = last_end == keepalive["stopAt"]
    notes = []
    if covering:
        hours = int(work_remain)
        minutes = int(round((work_remain - hours) * 60))
        remain_text = f"{hours}小时" if minutes == 0 else f"{hours}小时{minutes}分"
        notes.append(f"上班 {keepalive['workStart']} 时窗口还剩 {remain_text}")
    else:
        notes.append(f"上班 {keepalive['workStart']} 时没有进行中的窗口")
    if keepalive["mode"] == "chain":
        notes.append("窗口结束立刻开下一轮")
        if stop_aligned:
            notes.append(f"{keepalive['stopAt']} 刚好收窗，随后停发")
        else:
            notes.append(f"到 {keepalive['stopAt']} 不再新开，当前窗口会走到 {last_end}")
    else:
        notes.append("只在第一轮开始时开一次，之后等真实使用再起算")
        notes.append(f"第一轮到 {last_end} 结束，之后不再自动开窗")
    notes.append(f"{keepalive['stopAt']} 到 {keepalive['firstStart']} 停发")
    return {
        "mode": keepalive["mode"],
        "firstStart": keepalive["firstStart"],
        "stopAt": keepalive["stopAt"],
        "workStart": keepalive["workStart"],
        "reserveHours": keepalive["reserveHours"],
        "suggestedFirstStart": suggested_first_start(keepalive["workStart"], keepalive["reserveHours"]),
        "windows": windows,
        "workRemainHours": work_remain,
        "refreshes": refreshes,
        "quiet": {"from": keepalive["stopAt"], "to": keepalive["firstStart"]},
        "stopAligned": stop_aligned,
        "notes": notes,
    }


def load_keepalive_state() -> dict:
    empty = {
        "gpt": {"lastAttemptTs": 0, "lastOkTs": 0, "lastError": "", "lastOkAt": ""},
        "gemini": {"lastAttemptTs": 0, "lastOkTs": 0, "lastError": "", "lastOkAt": ""},
    }
    if not KEEPALIVE_STATE_PATH.exists():
        return empty
    try:
        raw = json.loads(KEEPALIVE_STATE_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return empty
    if not isinstance(raw, dict):
        return empty
    for key in ("gpt", "gemini"):
        item = raw.get(key)
        if isinstance(item, dict):
            empty[key].update(
                {
                    "lastAttemptTs": int(item.get("lastAttemptTs") or 0),
                    "lastOkTs": int(item.get("lastOkTs") or 0),
                    "lastError": str(item.get("lastError") or "")[:120],
                    "lastOkAt": str(item.get("lastOkAt") or "")[:32],
                }
            )
    return empty


def save_keepalive_state(state: dict) -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    tmp = KEEPALIVE_STATE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(KEEPALIVE_STATE_PATH)


def quota_window(quota: dict | None, key: str) -> dict | None:
    for item in (quota or {}).get("windows") or []:
        if item.get("key") == key:
            return item
    return None


def window_is_active(win: dict | None, last_ok_ts: int) -> bool:
    now = now_ts()
    if not win:
        return False
    reset = win.get("resetTs")
    remain = win.get("remainingPct")
    try:
        reset_ts_val = int(reset) if reset not in (None, "") else None
    except (TypeError, ValueError):
        reset_ts_val = None
    if reset_ts_val and reset_ts_val <= now:
        return False
    try:
        remain_val = None if remain is None else float(remain)
    except (TypeError, ValueError):
        remain_val = None
    if remain_val is not None and remain_val < 99.5:
        return True
    if last_ok_ts and reset_ts_val and reset_ts_val > last_ok_ts and now - last_ok_ts < KEEPALIVE_WINDOW_MIN * 60 + 180:
        return True
    if reset_ts_val:
        delta = reset_ts_val - now
        if abs(delta - KEEPALIVE_WINDOW_MIN * 60) <= 180:
            return False
        if reset_ts_val > now:
            return True
    return False


def keepalive_phase_text(phase: str) -> str:
    return {
        "off": "保活关闭",
        "quiet": "夜里停发",
        "watching": "保活监视中",
        "pinging": "正在开窗",
    }.get(phase, "保活关闭")


def keepalive_status(config: dict, quotas: dict | None = None) -> dict:
    keepalive = merge_keepalive((config or {}).get("keepalive"))
    state = load_keepalive_state()
    now = local_now()
    now_min = now.hour * 60 + now.minute
    first_min = parse_hhmm(keepalive["firstStart"], "第一轮开始")
    stop_min = parse_hhmm(keepalive["stopAt"], "停止时间")
    if not keepalive["enabled"]:
        phase = "off"
    elif _keepalive_runtime.get("pinging"):
        phase = "pinging"
    elif not in_active_hours(now_min, first_min, stop_min):
        phase = "quiet"
    else:
        phase = "watching"
    providers = {}
    mapping = (("gpt", "openai", "5h"), ("gemini", "antigravity", "gemini_5h"))
    for key, quota_id, window_key in mapping:
        quota = (quotas or {}).get(quota_id) or {}
        win = quota_window(quota, window_key)
        last_ok = int((state.get(key) or {}).get("lastOkTs") or 0)
        active = window_is_active(win, last_ok) if quota.get("available") else None
        providers[key] = {
            "enabled": keepalive[key]["enabled"],
            "model": keepalive[key]["model"],
            "windowActive": active,
            "resetAt": (win or {}).get("resetAt"),
            "remainingPct": (win or {}).get("remainingPct"),
            "lastOkAt": (state.get(key) or {}).get("lastOkAt") or "",
            "lastError": (state.get(key) or {}).get("lastError") or "",
            "quotaError": quota.get("error") if quota and not quota.get("available") else "",
        }
    return {
        "enabled": keepalive["enabled"],
        "phase": phase,
        "phaseText": keepalive_phase_text(phase),
        "providers": providers,
        "updatedAt": _keepalive_runtime.get("updatedAt") or "",
    }


def keepalive_overview(config: dict, quotas: dict | None = None) -> dict:
    keepalive = merge_keepalive((config or {}).get("keepalive"))
    return {
        "config": keepalive,
        "status": keepalive_status({"keepalive": keepalive}, quotas),
        "simulation": simulate_keepalive(keepalive),
        "geminiModels": list_gemini_keepalive_models(),
    }


def list_gemini_keepalive_models() -> list[dict]:
    now = time.time()
    if _gemini_model_cache["data"] and now - _gemini_model_cache["at"] < 300:
        return _gemini_model_cache["data"]
    try:
        port, csrf = antigravity_endpoint()
        data = antigravity_rpc(port, csrf, "GetAvailableModels", {"metadata": antigravity_metadata()})
    except Exception:
        return _gemini_model_cache["data"] or []
    models = ((data.get("response") or {}).get("models") or data.get("models") or {})
    rows = []
    if not isinstance(models, dict):
        return rows
    for model_id, info in models.items():
        low = str(model_id).lower()
        if "gemini" not in low:
            continue
        if not any(token in low for token in ("low", "lite", "flash")):
            continue
        name = ""
        if isinstance(info, dict):
            name = str(info.get("displayName") or model_id)
        rows.append({"id": str(model_id), "name": name or str(model_id)})
    rows.sort(key=lambda item: item["id"])
    _gemini_model_cache["at"] = now
    _gemini_model_cache["data"] = rows
    return rows


def antigravity_metadata() -> dict:
    return {
        "ideName": "antigravity",
        "extensionName": "antigravity",
        "locale": "zh-CN",
        "ideVersion": "unknown",
    }


def antigravity_rpc(port: int, csrf: str, method: str, payload: dict, timeout: int = 12) -> dict:
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/exa.language_server_pb.LanguageServerService/{method}",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Connect-Protocol-Version": "1",
            "X-Codeium-Csrf-Token": csrf,
            "User-Agent": "provider-usage-panel/1.0",
        },
        method="POST",
    )
    with localhost_urlopen(req, timeout) as resp:
        raw = resp.read().decode("utf-8")
    if not raw.strip():
        return {}
    return json.loads(raw)


def antigravity_endpoint() -> tuple[int, str]:
    servers = antigravity_processes()
    if not servers:
        raise FileNotFoundError("请先打开 Antigravity")
    last_error = "Antigravity 本机接口不可用"
    for pid, command in servers:
        csrf = antigravity_csrf(pid, command)
        if not csrf:
            last_error = "Antigravity 已打开，但缺少访问凭证"
            continue
        for port in antigravity_ports(pid):
            try:
                antigravity_rpc(
                    port,
                    csrf,
                    "GetAvailableModels",
                    {"metadata": antigravity_metadata()},
                    timeout=6,
                )
                return port, csrf
            except Exception:
                continue
    raise FileNotFoundError(last_error)


def find_codex_bin() -> str:
    found = local_os.find_codex_bin()
    if found:
        return found
    raise FileNotFoundError("未找到 Codex，无法给 GPT 开窗")


def safe_keepalive_error(exc: Exception) -> str:
    text = str(exc or "").strip() or "保活失败"
    text = re.sub(r"https?://\S+", "", text)
    text = re.sub(r"(Bearer|token|cookie|authorization)[=: ]+\S+", "", text, flags=re.I)
    return text[:120]


def ping_gpt(model: str) -> None:
    binary = find_codex_bin()
    workdir = tempfile.mkdtemp(prefix="quota-keepalive-")
    cmd = [
        binary,
        "exec",
        "--skip-git-repo-check",
        "--ephemeral",
        "--sandbox",
        "read-only",
        "-C",
        workdir,
        "-m",
        model,
        "-c",
        'model_reasoning_effort="low"',
        "-c",
        'model_verbosity="low"',
        "-c",
        "notify=[]",
        "-c",
        'approval_policy="never"',
        "只回复两个字母 ok，不要调用任何工具，不要读写文件。",
    ]
    try:
        proc = subprocess.run(
            cmd,
            cwd=workdir,
            capture_output=True,
            text=True,
            timeout=90,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("GPT 保活超时") from exc
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
    if proc.returncode != 0:
        raise RuntimeError("GPT 保活失败，请确认 Codex 已用 ChatGPT 登录")


def resolve_gemini_model_enum(port: int, csrf: str, model_id: str) -> str:
    if model_id.startswith("MODEL_"):
        return model_id
    data = antigravity_rpc(port, csrf, "GetAvailableModels", {"metadata": antigravity_metadata()})
    models = ((data.get("response") or {}).get("models") or data.get("models") or {})
    info = models.get(model_id) if isinstance(models, dict) else None
    enum = (info or {}).get("model") if isinstance(info, dict) else ""
    if not enum:
        raise RuntimeError("当前 Antigravity 没有这个 Gemini 模型")
    return str(enum)


def ping_gemini(model: str) -> None:
    port, csrf = antigravity_endpoint()
    enum = resolve_gemini_model_enum(port, csrf, model)
    start_error = "Antigravity 无法开始对话"
    cascade_id = ""
    for source in (
        "CORTEX_TRAJECTORY_SOURCE_INTERACTIVE_CASCADE",
        "CORTEX_TRAJECTORY_SOURCE_CASCADE_CLIENT",
        "CORTEX_TRAJECTORY_SOURCE_JETBOX",
    ):
        try:
            started = antigravity_rpc(
                port,
                csrf,
                "StartCascade",
                {
                    "metadata": antigravity_metadata(),
                    "source": source,
                    "trajectoryType": "CORTEX_TRAJECTORY_TYPE_CASCADE",
                    "interactionMode": "INTERACTION_MODE_INTERACTIVE",
                },
            )
            cascade_id = str(started.get("cascadeId") or (started.get("response") or {}).get("cascadeId") or "")
            if cascade_id:
                break
        except urllib.error.HTTPError as exc:
            start_error = f"Antigravity 无法开始对话（HTTP {exc.code}）"
            continue
        except Exception:
            continue
    if not cascade_id:
        raise RuntimeError(start_error)
    antigravity_rpc(
        port,
        csrf,
        "SendUserCascadeMessage",
        {
            "cascadeId": cascade_id,
            "items": [{"text": "只回复两个字母 ok，不要调用工具。"}],
            "blocking": False,
            "metadata": antigravity_metadata(),
            "cascadeConfig": {
                "plannerConfig": {
                    "planModel": enum,
                    "requestedModel": {"model": enum},
                }
            },
        },
        timeout=20,
    )


def invalidate_quota_cache() -> None:
    with _quota_lock:
        _quota_cache["at"] = 0.0
        _quota_cache["data"] = None


def query_keepalive_quota(kind: str) -> dict:
    try:
        return QUOTA_FUNCS[kind]({})
    except FileNotFoundError as exc:
        return {"available": False, "windows": [], "error": str(exc)}
    except Exception:
        return {"available": False, "windows": [], "error": "额度查询失败"}


def should_ping_now(keepalive: dict, window_active: bool) -> bool:
    if window_active:
        return False
    now = local_now()
    now_min = now.hour * 60 + now.minute
    first_min = parse_hhmm(keepalive["firstStart"], "第一轮开始")
    stop_min = parse_hhmm(keepalive["stopAt"], "停止时间")
    if not in_active_hours(now_min, first_min, stop_min):
        return False
    if keepalive["mode"] == "once":
        elapsed = (now_min - first_min) % DAY_MIN
        return elapsed < KEEPALIVE_WINDOW_MIN
    return True


def mark_keepalive_attempt(state: dict, key: str, ok: bool, error: str = "") -> None:
    item = state.setdefault(key, {})
    item["lastAttemptTs"] = now_ts()
    if ok:
        item["lastOkTs"] = now_ts()
        item["lastOkAt"] = local_now().strftime("%m-%d %H:%M")
        item["lastError"] = ""
    else:
        item["lastError"] = error[:120]


def tick_keepalive() -> None:
    config = load_ratio_config()
    keepalive = merge_keepalive(config.get("keepalive"))
    _keepalive_runtime["updatedAt"] = local_now().strftime("%H:%M:%S")
    if not keepalive["enabled"]:
        _keepalive_runtime["phase"] = "off"
        return
    now = local_now()
    now_min = now.hour * 60 + now.minute
    first_min = parse_hhmm(keepalive["firstStart"], "第一轮开始")
    stop_min = parse_hhmm(keepalive["stopAt"], "停止时间")
    if not in_active_hours(now_min, first_min, stop_min):
        _keepalive_runtime["phase"] = "quiet"
        return
    with _keepalive_lock:
        if _keepalive_runtime.get("pinging"):
            return
        _keepalive_runtime["pinging"] = True
        _keepalive_runtime["phase"] = "watching"
    try:
        state = load_keepalive_state()
        jobs = (
            ("gpt", "openai", "5h", ping_gpt),
            ("gemini", "antigravity", "gemini_5h", ping_gemini),
        )
        pinged = False
        for key, kind, window_key, ping in jobs:
            if not keepalive[key]["enabled"]:
                continue
            last_attempt = int((state.get(key) or {}).get("lastAttemptTs") or 0)
            if last_attempt and now_ts() - last_attempt < KEEPALIVE_COOLDOWN_SEC:
                continue
            quota = query_keepalive_quota(kind)
            if not quota.get("available"):
                mark_keepalive_attempt(state, key, False, quota.get("error") or "额度查询失败")
                continue
            win = quota_window(quota, window_key)
            active = window_is_active(win, int((state.get(key) or {}).get("lastOkTs") or 0))
            if not should_ping_now(keepalive, active):
                continue
            _keepalive_runtime["phase"] = "pinging"
            try:
                ping(keepalive[key]["model"])
                mark_keepalive_attempt(state, key, True)
                pinged = True
            except Exception as exc:
                mark_keepalive_attempt(state, key, False, safe_keepalive_error(exc))
        save_keepalive_state(state)
        if pinged:
            invalidate_quota_cache()
    finally:
        with _keepalive_lock:
            _keepalive_runtime["pinging"] = False
            if _keepalive_runtime.get("phase") == "pinging":
                _keepalive_runtime["phase"] = "watching"


def keepalive_loop() -> None:
    while True:
        try:
            tick_keepalive()
        except Exception:
            _keepalive_runtime["phase"] = "watching"
        time.sleep(KEEPALIVE_TICK_SEC)


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(WEB), **kwargs)

    def log_message(self, fmt: str, *args) -> None:
        return

    def _send_json(self, payload: dict, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _same_origin(self) -> bool:
        origin = self.headers.get("Origin")
        if not origin:
            return True
        return origin in {f"http://{HOST}:{PORT}", f"http://localhost:{PORT}"}

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/api/config":
            try:
                self._send_json(load_ratio_config())
            except Exception:
                self._send_json({"error": "读取配置失败"}, 500)
            return
        if parsed.path == "/api/doctor":
            try:
                secrets = load_provider_secrets()
                quotas = fetch_quotas()
                providers = []
                for group in PROVIDER_GROUPS:
                    if not group["quota"]:
                        continue
                    quota = quotas.get(group["id"]) or {}
                    providers.append(
                        {
                            "id": group["id"],
                            "available": bool(quota.get("available")),
                            "error": quota.get("error"),
                            "secretSource": sources.SOURCE_LABELS.get(
                                (secrets.get(group["id"]) or {}).get("source") or "",
                                "本机登录" if group["quota"] in LOCAL_QUOTA_KINDS else "未找到",
                            ),
                        }
                    )
                self._send_json(
                    {
                        "platform": "windows" if local_os.IS_WINDOWS else ("macos" if local_os.IS_MAC else "other"),
                        "sources": sources.probe_local_sources(),
                        "secretSources": sources.secret_source_summary(secrets),
                        "providers": providers,
                        "hint": (
                            "先按当前电脑自测。失败时只记录现象，不要打印凭证。"
                            "本项目主要提供前端和思路。"
                        ),
                    }
                )
            except Exception:
                self._send_json({"error": "自测失败"}, 500)
            return
        if parsed.path == "/api/overview":
            qs = parse_qs(parsed.query)
            range_key = (qs.get("range") or ["7d"])[0]
            try:
                self._send_json(overview(range_key))
            except FileNotFoundError as exc:
                self._send_json({"error": str(exc)}, 500)
            except Exception:
                self._send_json({"error": "读取用量失败"}, 500)
            return
        if parsed.path == "/api/keepalive":
            try:
                config = load_ratio_config()
                quotas = fetch_quotas()
                self._send_json(keepalive_overview(config, quotas))
            except Exception:
                self._send_json({"error": "读取保活配置失败"}, 500)
            return
        if parsed.path in {"/", "/index.html"}:
            self.path = "/index.html"
        return super().do_GET()

    def _read_json_body(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError as exc:
            raise ValueError("请求长度无效") from exc
        if length <= 0 or length > CONFIG_BODY_LIMIT:
            raise ValueError("配置内容无效")
        payload = json.loads(self.rfile.read(length).decode("utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("配置格式不正确")
        return payload

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path not in {"/api/config", "/api/keepalive", "/api/keepalive/simulate"}:
            self._send_json({"error": "不支持的请求"}, 404)
            return
        if not self._same_origin():
            self._send_json({"error": "只接受本机页面保存配置"}, 403)
            return
        try:
            payload = self._read_json_body()
            if parsed.path == "/api/config":
                self._send_json(save_ratio_config(payload))
                return
            if parsed.path == "/api/keepalive/simulate":
                incoming = payload.get("keepalive") if isinstance(payload.get("keepalive"), dict) else payload
                self._send_json(simulate_keepalive(merge_keepalive(incoming, strict=True)))
                return
            saved = save_keepalive_config(payload)
            config = load_ratio_config()
            self._send_json(keepalive_overview(config, fetch_quotas()))
        except ValueError as exc:
            self._send_json({"error": str(exc)}, 400)
        except Exception:
            self._send_json({"error": "保存配置失败"}, 500)


def serve() -> None:
    os.chdir(WEB)
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    url = f"http://{HOST}:{PORT}/"
    print(f"供应商用量面板已启动：{url}")
    print("本项目主要提供前端和思路。请本地 AI 先按当前电脑自测功能是否正常。")
    print("不依赖某一种切换软件。读不到额度时，按本机实际登录方式补读取。")
    print("统计范围不含 OpenClaw。关闭本窗口即停止面板。")
    threading.Thread(target=keepalive_loop, name="keepalive", daemon=True).start()
    threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
    finally:
        server.server_close()


if __name__ == "__main__":
    serve()
