# Agent 管理大师

给后续接手的 AI 看。先读这份，再改代码。

## 项目目的

帮助每个人管理自己的 AI 套餐额度。面板只读取**当前这台电脑**上的登录和剩余额度，用来判断重置前能不能用完。它不提供多人共享同一份额度，也不把某个人的 token 发给别人。

本项目主要提供前端和思路。不要假设每台电脑都装了 CC Switch，也不要假设现成读取一定能在新电脑上直接成功。

## 接手后先自测

1. 运行 `scripts/doctor.py`，确认本机来源，不要打印凭证。
2. 启动面板。
3. 打开 `/api/doctor` 和页面，逐项看各供应商是否读到额度。
4. 失败时只记录现象。按 [docs/SOURCES.md](docs/SOURCES.md) 查看这台电脑实际用的软件或登录方式，再补读取。
5. Windows 再读 [docs/WINDOWS.md](docs/WINDOWS.md)。未实测的项不要写成已经通过。

## 运行边界

- 只监听 `127.0.0.1:18765`
- 不把 token、cookie、账号写进页面、日志或 git
- OpenClaw 暂不统计
- 窗口保活默认关闭。打开后会发真实请求并消耗额度
- 模拟器只排时间，不发请求
- 没有 CC Switch 时，面板仍要能打开

## 目录

- `app.py`：面板服务、额度查询、保活调度
- `sources.py`：从 CC Switch、其他软件、客户端配置、环境变量读取供应商凭证
- `local_os.py`：macOS / Windows 的本机路径、进程、cookie 解密
- `web/`：页面
- `config.json`：扣费比例和保活默认值
- `scripts/doctor.py`：本机条件检查，不输出密钥
- `docs/SOURCES.md`：有软件、其他软件、没有软件时的读取方案
- `docs/WINDOWS.md`：Windows 方案和未验证项

## 改代码时

1. 先判断改动属于 macOS、Windows，还是两边共用。
2. 新增本机路径或系统命令时，写进 `local_os.py`，不要在 `app.py` 里再写死 Mac 路径。
3. 新增凭证来源时，写进 `sources.py`，并保持“先找到的不覆盖”。
4. Windows 改动如果当前机器不是 Windows，要在 `docs/WINDOWS.md` 写明未实测，不要写成已经通过。
5. 不要提交 `data/quota-snapshots.json`、`data/keepalive-state.json`、`__pycache__/`。
6. 不要把面板改成局域网或公网监听，除非用户明确要求并补上访问控制。

## 各供应商读哪里

| 供应商 | 本机来源 | 没有 CC Switch 时 |
| --- | --- | --- |
| GLM / Kimi / MiniMax | 先找本机密钥，再查官方套餐接口 | 读其他切换软件、Claude/Codex 配置或环境变量 |
| GPT | `~/.codex/auth.json`，请求 ChatGPT 用量接口 | 直接读 Codex 登录 |
| Cursor | macOS 钥匙串；失败再读本机状态库 | 直接读本机 Cursor 登录 |
| Antigravity | 本机 `language_server` | 先打开 Antigravity，再读本机端口和凭证 |
| Muse | 浏览器里已登录的 muse.ai | 直接读本机浏览器登录 |
| Claude | 汇总 Cursor API 与 Antigravity 的 Claude/GPT 窗口 | 跟随上面两项 |

Windows 上 GLM / Kimi / MiniMax 的配置文件仍在用户目录，例如 `%USERPROFILE%\.claude\settings.json`、`%USERPROFILE%\.codex\config.toml`。CC Switch 数据库是 `%USERPROFILE%\.cc-switch\cc-switch.db`。
