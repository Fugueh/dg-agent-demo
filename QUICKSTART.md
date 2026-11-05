# 快速上手

目标：拿到这个 `demo_app` 目录后，几条命令跑起来，在浏览器里看到演示。全程不需要 ORCA，也不需要集群。

## 0. 你需要什么

- **Python 3.9 及以上**（Windows / macOS / Linux 都行）。后端只用标准库，**不装任何包也能跑**。
- **浏览器**：Chrome 或 Edge 的较新版本。
- 可选 **RDKit**：装了以后，SMILES 的任何写法都能匹配到预置配体；不装时只认规范 SMILES、编号（`L19`）和名称。
- 可选 **DeepSeek API Key**：不填就用预写的离线讲解，流程完整可走。

已测试（Windows 11）：Python 3.10.22 + RDKit 2026.03.6（conda）；Python 3.14 + RDKit 2026.03.6（venv + pip）；Python 3.14 不装 RDKit。三种都能通过 `selftest.py`。

## 1. 最省事：双击「启动演示.bat」（Windows）

拿到的是压缩包时，**先完整解压**，再双击文件夹里的 **`启动演示.bat`**。它会：

1. 检查 Python 3.9+；
2. 首次运行时建本地环境 `.venv` 并装可选依赖 RDKit（要联网，约 1–3 分钟；装不上也不影响演示）；
3. 自动选端口（8000 被占用就顺延到 8001–8010），启动 `server.py`；
4. 自动打开浏览器到 `http://127.0.0.1:<端口>/`。

停止：关闭那个黑窗口，或按 `Ctrl+C`。

> **不要直接双击 `web/index.html`**：没有本地服务就没有数据和 AI 接口，页面会提示"这个页面不能直接双击打开"。

## 2. 装环境（三选一，手动方式）

在 `demo_app` 目录下执行。

**A. conda（推荐，与开发机一致）**

```bash
conda env create -f environment.yml
conda activate dg_demo
```

**B. pip + 虚拟环境**

```bash
python -m venv .venv
```

激活：Windows 用 `.venv\Scripts\activate`，macOS / Linux 用 `source .venv/bin/activate`。然后：

```bash
pip install -r requirements.txt
```

**C. 什么都不装**：直接用系统里的 Python 3.9+，跳到第 2 步。

## 3. 自检

```bash
python selftest.py
```

它会临时起一个服务，检查数据文件、页面、各个接口和离线讲解，最后打印"全部通过"。不会改任何文件。

## 4. 启动

```bash
python server.py
```

浏览器打开终端里打印的地址（默认 http://127.0.0.1:8000/）。演示现场没有网络时用：

```bash
python server.py --offline
```

停止：在终端按 `Ctrl+C`。端口被占用时加 `--port 8010`。

## 5. 接 DeepSeek

页面右上角点 **「设置」**：

1. 接口地址：官方 `https://api.deepseek.com`；甲方内网部署时填内网地址（任何 OpenAI 兼容接口都行）。
2. 模型：如 `deepseek-chat`、`deepseek-flash`。
3. API Key：填进去，先点「测试连接」，再「保存」。

保存后写进 `demo_app/config.json`，下次启动仍有效。也可以手写这个文件，字段同 `config.example.json`。配好后再跑一次 `python selftest.py`，会多一项"DeepSeek 真实调用"。

## 6. 走一遍演示

左侧点示例「L19 四甲基脲」→ 选 Eu³⁺ → 依次点"下一步"到第 7 步。右侧对话框每步自动讲解，也可以随时提问。对话框右上角可以清屏、全屏；拖动对话框左边缘可以改宽度。

## 附：交给编程智能体执行

用 DeepSeek 或其他编程智能体（harness）接手时，可以把下面这段原样贴给它：

> 在 `demo_app` 目录下：
> 1. 运行 `python --version`，确认 ≥ 3.9；有 conda 就 `conda env create -f environment.yml` 并激活 `dg_demo`，否则 `pip install -r requirements.txt`（可选）。
> 2. 运行 `python selftest.py`，输出必须以"全部通过"结尾、退出码为 0；有失败项就按失败说明处理。
> 3. 运行 `python server.py`（长期运行，放到后台或单独的终端），打开 http://127.0.0.1:8000/ 确认页面加载。
> 4. 不要修改 `web/data/`（预计算数据），不要创建或提交 `config.json`，不要把 `host` 改成 `0.0.0.0`。

## 常见问题

| 现象 | 处理 |
|---|---|
| `python` 不是命令 / 版本低于 3.9 | 试 `python3` 或 `py -3`；或用方案 A 的 conda 环境 |
| 页面显示"初始化失败" | 必须通过 `server.py` 打开页面，不能直接双击 `index.html` |
| 端口被占用（`Address already in use` / `WinError 10048`） | `python server.py --port 8010` |
| 状态显示"DeepSeek 未连通" | 在「设置」里点「测试连接」：检查网络、接口地址和 key |
| 回答在句中被截断，气泡下有提示 | 在 `config.json` 里调大 `max_tokens`（默认 4000） |
| 换了一种 SMILES 写法就匹配不上 | 没装 RDKit，见第 1 步；或直接输入编号如 `L19` |
| Windows 终端里中文乱码 | 用 `python -X utf8 server.py` 启动 |

## 注意

- 服务没有鉴权，默认只监听本机。**不要**把 `host` 改成 `0.0.0.0` 放到公网。
- `config.json` 里是明文 key，**不要提交到 git、不要打包发给别人**。
- 要改什么去哪里：讲解内容在 `prompts/`，DeepSeek 调用在 `server.py` 的 `stream_llm` / `build_messages`，界面在 `web/app.js`。完整说明见 `README.md`。
