# 本机读取方案

本项目主要提供前端和思路。每台电脑上的软件、登录方式和路径都可能不同。本地 AI 要先按当前电脑自测，再决定补哪一种读取。

不要把 token、cookie、账号写进页面、日志或 git。自测失败时只记录现象。

## 先自测

1. 运行 `python3 scripts/doctor.py` 或 Windows 的 `py -3 scripts/doctor.py`。
2. 启动面板。
3. 打开 `http://127.0.0.1:18765/api/doctor`。
4. 再打开面板页面，核对各供应商是否显示剩余额度。
5. 某一家失败时，先看这台电脑实际用什么软件登录，再补读取。不要假设一定有 CC Switch。

`/api/doctor` 只返回来源是否找到、额度是否读到、失败原因。它不返回凭证。

## 读取顺序

同一家供应商按下面顺序找凭证。先找到的留下，后面的不覆盖。

1. CC Switch：`cc-switch.db`，以及同目录下的 `providers/*.json`
2. 其他切换软件：当前实现了 Claude Code Router 的 `~/.claude-code-router/config.json`
3. 客户端配置：
   - Claude Code：`~/.claude/settings.json`
   - Claude Desktop：macOS 在 `~/Library/Application Support/Claude/claude_desktop_config.json`，Windows 在 `%APPDATA%\Claude\claude_desktop_config.json`
   - Codex：`~/.codex/config.toml` 里的 `ANTHROPIC_AUTH_TOKEN` 和 `ANTHROPIC_BASE_URL`
4. 没有切换软件时，读环境变量：
   - `ANTHROPIC_AUTH_TOKEN` / `ANTHROPIC_API_KEY` + `ANTHROPIC_BASE_URL`
   - `ZHIPU_API_KEY` / `GLM_API_KEY` / `BIGMODEL_API_KEY` / `ZAI_API_KEY`
   - `KIMI_API_KEY` / `MOONSHOT_API_KEY`
   - `MINIMAX_API_KEY`

用接口地址判断供应商：

- 含 `bigmodel`、`z.ai`、`zhipu`、`glm` → 智谱 GLM
- 含 `kimi`、`moonshot` → Kimi
- 含 `minimax` → MiniMax

## 不经过切换软件、直接读本机登录

这些不依赖 CC Switch：

| 供应商 | 直接读取 |
| --- | --- |
| GPT | `~/.codex/auth.json`，再查 ChatGPT 用量接口 |
| Cursor | macOS 钥匙串；否则读本机 Cursor 状态库 |
| Antigravity | 本机已打开的 `language_server` |
| Muse | 本机浏览器里已登录的 muse.ai |
| WorkBuddy | 本机 WBIPC |

GLM / Kimi / MiniMax 查的是官方套餐接口，但需要先从上面的本机来源拿到密钥。

## 其他软件怎么补

如果当前电脑用的是名单之外的软件：

1. 只在这台电脑上找该软件的本地配置、环境变量或已登录客户端。
2. 取出查询套餐所需的 token 和接口地址。
3. 按上面的地址规则归到 GLM / Kimi / MiniMax。
4. 把新来源加进 `sources.py`，并继续遵守“先找到的不覆盖”。
5. 补完后重新跑 doctor 和 `/api/doctor`。

不要为了省事改去收集用户密码，也不要把别人电脑上的路径写死成唯一方案。

## 没有 CC Switch 时

面板仍要能打开。没有 CC Switch 数据库时，用量记录可以为空，但额度查询继续走其他来源和本机登录。

Windows 路径差异见 [WINDOWS.md](WINDOWS.md)。
