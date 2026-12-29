# Agent 管理大师

给后续接手的 AI 看。先读这份，再改代码。

## 项目目的

帮助每个人管理自己的 AI 套餐额度。面板只读取**当前这台电脑**上的登录和剩余额度，用来判断重置前能不能用完。它不提供多人共享同一份额度，也不把某个人的 token 发给别人。

## 运行边界

- 只监听 `127.0.0.1:18765`
- 不把 token、cookie、账号写进页面、日志或 git
- OpenClaw 暂不统计
- 窗口保活默认关闭。打开后会发真实请求并消耗额度
- 模拟器只排时间，不发请求

## 目录

- `app.py`：面板服务、额度查询、保活调度
- `local_os.py`：macOS / Windows 的本机路径、进程、cookie 解密
- `web/`：页面
- `config.json`：扣费比例和保活默认值
- `scripts/doctor.py`：本机条件检查，不输出密钥
- `docs/WINDOWS.md`：Windows 方案和未验证项

## 改代码时

1. 先判断改动属于 macOS、Windows，还是两边共用。
2. 新增本机路径或系统命令时，写进 `local_os.py`，不要在 `app.py` 里再写死 Mac 路径。
3. Windows 改动如果当前机器不是 Windows，要在 `docs/WINDOWS.md` 写明未实测，不要写成已经通过。
4. 不要提交 `data/quota-snapshots.json`、`data/keepalive-state.json`、`__pycache__/`。
5. 不要把面板改成局域网或公网监听，除非用户明确要求并补上访问控制。

## 各供应商读哪里

| 供应商 | 本机来源 | Windows 要点 |
| --- | --- | --- |
| GLM / Kimi / MiniMax | `~/.cc-switch/cc-switch.db` 里的供应商配置 | Windows 同样是 `%USERPROFILE%\.cc-switch\cc-switch.db` |
| GPT | `~/.codex/auth.json`，请求 ChatGPT 用量接口 | 路径相同 |
| Cursor | macOS 钥匙串；失败再读本机状态库 | 没有 `security` 命令，读 `%APPDATA%\Cursor\User\globalStorage\state.vscdb` |
| Antigravity | 本机 `language_server` | 用 PowerShell 读进程命令行里的 `--csrf_token`，再用 `netstat` 找监听端口；HTTP 失败时再试本机 HTTPS |
| Muse | 浏览器里已登录的 muse.ai | Windows 用 DPAPI 解开 Chrome/Edge 的 Local State 密钥，再解 cookie |
| Claude | 汇总 Cursor API 与 Antigravity 的 Claude/GPT 窗口 | 跟随上面两项 |

## Windows 接手顺序

1. 读 `docs/WINDOWS.md`
2. 运行 `py -3 scripts/doctor.py`
3. 运行 `py -3 app.py`
4. 打开 `http://127.0.0.1:18765/`
5. 逐项核对 GPT、Cursor、Antigravity、Muse。失败时只记录现象，不要打印凭证
