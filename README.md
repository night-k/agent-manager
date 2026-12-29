# Agent 管理大师

帮助每个人管理自己的 AI 套餐。面板在本机查看各供应商还剩多少额度，以及重置前能不能用完。它读取的是当前电脑上的登录，不会把一个人的额度共享给另一个人。

OpenClaw 暂不统计。

## 打开

macOS：双击 `启动用量面板.command`，或运行：

```bash
python3 app.py
```

Windows：双击 `启动用量面板.bat`，或运行：

```bat
py -3 scripts/doctor.py
py -3 app.py
```

浏览器会打开 `http://127.0.0.1:18765/`。

Windows 方案见 [docs/WINDOWS.md](docs/WINDOWS.md)。后续 AI 先读 [AGENTS.md](AGENTS.md)。

## 看什么

- 各供应商还剩多少额度、按最快速度大约还能用多久
- 对照重置时间，看重置前能不能用完
- 智谱 GLM / Kimi / MiniMax / GPT / Cursor / Antigravity / Muse 的本机套餐剩余
- Muse 读取本机浏览器已登录的 muse.ai 用量

扣减比例写在 `config.json`，也可在面板里改。

## 窗口保活

GPT 和 Antigravity Gemini 的 5 小时窗口可以保活。默认关闭。打开后会发真实请求，每次扣一点额度。模拟器只排时间，不发请求。

## 给别人用

把仓库发给对方，对方在自己的电脑上启动。每个人看到的都是自己的额度。

不要提交这些文件：

- `data/quota-snapshots.json`
- `data/keepalive-state.json`
- 任何 token、cookie、登录文件

当前 Windows 代码已按本机路径接入，但还需要在 Windows 实机验收。
