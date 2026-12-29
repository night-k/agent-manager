# Windows 方案

目标：同一套面板在 Windows 上读取**这台电脑自己的** AI 额度。下面是实现约定。当前发布环境是 macOS，Windows 路径已按公开资料和本机接口写法接入，但还没有在 Windows 实机跑通。

本项目主要提供前端和思路。Windows 上也不要假设一定有 CC Switch。本地 AI 要先按这台 Windows 电脑自测，再按实际软件或登录方式补读取。完整顺序见 [SOURCES.md](SOURCES.md)。

## 启动

1. 安装 Python 3.10 或更高版本，并确保 `py -3` 或 `python` 可用。
2. 双击 `启动用量面板.bat`，或在项目目录执行：

```bat
py -3 scripts/doctor.py
py -3 app.py
```

3. 浏览器打开 `http://127.0.0.1:18765/`。

不要改成 `0.0.0.0`。这个面板没有登录校验，只适合本机使用。

## 路径对照

| 用途 | macOS | Windows |
| --- | --- | --- |
| CC Switch 数据库 | `~/.cc-switch/cc-switch.db` | `%USERPROFILE%\.cc-switch\cc-switch.db` |
| Claude Code 配置 | `~/.claude/settings.json` | `%USERPROFILE%\.claude\settings.json` |
| Claude Code Router | `~/.claude-code-router/config.json` | `%USERPROFILE%\.claude-code-router\config.json` |
| Codex 登录 | `~/.codex/auth.json` | `%USERPROFILE%\.codex\auth.json` |
| Codex 配置 | `~/.codex/config.toml` | `%USERPROFILE%\.codex\config.toml` |
| Cursor 状态库 | `~/Library/Application Support/Cursor/User/globalStorage/state.vscdb` | `%APPDATA%\Cursor\User\globalStorage\state.vscdb` |
| Chrome 用户目录 | `~/Library/Application Support/Google/Chrome` | `%LOCALAPPDATA%\Google\Chrome\User Data` |
| Edge 用户目录 | `~/Library/Application Support/Microsoft Edge` | `%LOCALAPPDATA%\Microsoft\Edge\User Data` |

如果 CC Switch 改过配置目录，设置环境变量 `CC_SWITCH_CONFIG_DIR` 指向该目录。数据库不要放在 WSL 路径里，SQLite 锁在那里会失败。

## 各能力怎么接

### GLM / Kimi / MiniMax

先找本机密钥，再用各自官方用量接口查询。Windows 与 macOS 相同，读取顺序见 [SOURCES.md](SOURCES.md)。没有 CC Switch 时，继续读 Claude Code、Claude Desktop、Codex 配置或环境变量。

### GPT

继续读 Codex 的 `auth.json`。保活时查找 `codex`、`codex.cmd`、`codex.exe`。必须走 ChatGPT 登录，不能误打到其他供应商。

### Cursor

Windows 没有 macOS 的 `security` 命令。读取顺序：

1. `%USERPROFILE%\.cursor\sdk\auth.json`
2. `%APPDATA%\Cursor\User\globalStorage\state.vscdb` 里的 `cursorAuth/accessToken`

如果状态库里的 token 只能登录、不能查套餐，需要再补 Windows 凭据读取。补的时候不要把 token 写进日志。

### Antigravity

Windows 上进程名通常是 `language_server.exe` 或 `language_server_windows_x64.exe`。

1. 用 PowerShell `Get-CimInstance Win32_Process` 找出命令行同时包含 `language_server` 和 `antigravity` 的进程。
2. 从命令行读取 `--csrf_token`。
3. 用 `netstat -ano -p tcp` 找出该 PID 在本机监听的端口。
4. 先请求 `http://127.0.0.1:<port>/exa.language_server_pb.LanguageServerService/...`。
5. HTTP 失败时，再请求同一端口的 HTTPS。本机证书是自签的，只对 `127.0.0.1` 跳过校验。
6. 请求头继续带 `X-Codeium-Csrf-Token`。

查看前要先打开 Antigravity。端口和 token 每次启动都会变，不要写死。

### Muse

Windows 不读 Safari。读取 Chrome / Edge / Brave：

1. 从用户目录的 `Local State` 取出 `os_crypt.encrypted_key`。
2. 去掉 `DPAPI` 前缀，用当前 Windows 用户的 DPAPI 解密，得到 AES 密钥。
3. 复制 cookie 数据库后再查询，避免浏览器锁库。
4. `v10` / `v11` / `v20` cookie 用 AES-GCM 解密。

如果新版 Chrome 改成应用绑定加密，当前 DPAPI 步骤会失败。那时页面应提示读不到浏览器登录，不要改去收集用户密码。

## 给后续 AI 的验收清单

在 Windows 实机上逐项记录通过或失败，不要编造结果：

- `py -3 scripts/doctor.py` 能跑完，且不打印密钥
- `/api/doctor` 能返回各自测结果，且不打印密钥
- 面板只监听 `127.0.0.1:18765`
- 没有 CC Switch 时，面板仍能打开
- 已登录的 GLM / Kimi / MiniMax 能显示剩余
- 已登录的 GPT 能显示 5 小时和周剩余
- 已登录的 Cursor 能显示周期剩余
- 打开 Antigravity 后能显示 Gemini 剩余
- Chrome 或 Edge 已登录 muse.ai 后能显示周剩余
- 保活默认关闭；模拟器不发请求

未在 Windows 实机验证前，README 和发布说明都要保留“Windows 待实机验收”。
