# 快速上手

目标：拿到这个 `demo_app` 目录后，几条命令跑起来，在浏览器里看到演示。全程不需要 ORCA，也不需要集群。

## 0. 你需要什么

- **Python 3.9 及以上**（Windows / macOS / Linux 都行）。后端只用标准库，**不装任何包也能跑**。
- **浏览器**：Chrome 或 Edge 的较新版本。
- 可选 **RDKit**：装了以后，可先规范化 SMILES，再通过 InChIKey 匹配预置配体；不装时只认规范 SMILES、编号（`L19`）和名称。
- 可选 **DeepSeek API Key**：不填就用预写的离线讲解，流程完整可走。

已测试（Windows 11）：Python 3.10.22 + RDKit 2026.03.6（conda）；Python 3.14 + RDKit 2026.03.6（venv + pip）；Python 3.14 不装 RDKit。三种都能通过自检（`check` 子命令）。

## 1. 最省事：双击「start_demo.bat」（Windows）

拿到的是压缩包时，**先完整解压**，再双击文件夹里的 **`start_demo.bat`**。它会：

1. 检查 Python 3.9+；
2. 检测并直接复用已有 `.venv`、conda 或系统解释器；无可用解释器时提供手动路径与下载入口；
3. 自动选端口（8000 被占用就顺延到 8001–8010），启动服务（`python -m ligand_demo launch`）；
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
pip install -e ".[rdkit]" -i https://mirrors.ustc.edu.cn/pypi/simple
```

（不需要 RDKit 就用 `pip install -e .`；开发者再加 `dev` 组：`.[dev,rdkit]`。依赖版本只写在 `pyproject.toml`。）

**C. 不装第三方包**：直接用系统里的 Python 3.9+，只执行 `pip install -e .`（只登记本项目自身，没有任何第三方依赖），然后跳到第 3 节。不想往这个 Python 里装任何东西时，先在 `demo_app` 目录下设置 `PYTHONPATH=src`（PowerShell：`$env:PYTHONPATH='src'`），下文的 `python -m ligand_demo` 同样可用；双击 `start_demo.bat` 就是这样做的。

## 3. 自检

```bash
python -m ligand_demo check
```

它会临时起一个服务，检查数据文件、页面、各个接口和离线讲解，最后打印"全部通过"。若配置了 API Key，还会测试真实模型调用并消耗少量额度；只做本地检查可用 `python -m ligand_demo check --config config.example.json`。

## 4. 启动

```bash
python -m ligand_demo
```

（等同 `python -m ligand_demo serve`。想自动选端口并打开浏览器，用 `python -m ligand_demo launch`。）浏览器打开终端里打印的地址（默认 http://127.0.0.1:8000/）。演示现场没有网络时用：

```bash
python -m ligand_demo --offline
```

停止：在终端按 `Ctrl+C`。端口被占用时加 `--port 8010`。

## 5. 接 DeepSeek

页面右上角点 **「设置」**：

1. 接口地址：官方 `https://api.deepseek.com`；甲方内网部署时填内网地址（需兼容 Chat Completions 流式响应；聊天操作还需支持工具调用）。
2. 模型：如 `deepseek-chat`、`deepseek-flash`。
3. API Key：填进去，先点「测试连接」，再「保存」。

勾选“保存到 config.json”后才会写入 `demo_app/config.json`，否则仅本次运行有效。也可以手写这个文件，字段同 `config.example.json`。配好后再跑一次 `python -m ligand_demo check`，会多一项"DeepSeek 真实调用"。

## 6. 走一遍演示

先看 [README 的截图标注图](README.md#网页布局与功能)，认识左侧流程和右侧对话区。

**按钮操作**：第 1 步从下拉菜单选择 L06（也可输入编号、名称或 SMILES），选择 Eu³⁺，依次推进到第 7 步。第 3、5 步显示当前取代反应式，第 6 步查看 ΔG 与排名，第 7 步打印或另存为 PDF。

**在线对话**：可以依次发送：

1. `希望多齿、有硫配位，推荐 3～4 个配体。`
2. `那就第一个。`
3. `选 Eu。`
4. `下一步。`

也可以说“随便选一个配体和一个金属，按顺序跑流程”。执行前会简述计划，每次工具操作后说明结果；调用记录可展开查看参数和回执。最多连续执行四轮工具调用，暂停后说“继续”；第 5 步需等待日志回放完成再推进。

**不使用 API Key 体验工具调用**：

```bash
python -m ligand_demo --mock
```

模拟模式只支持有限固定表达，例如“希望多齿、有硫配位”“那就第一个”“选 Eu”“下一步”，不代表真实模型能力。请直接运行上述命令，`start_demo.bat` / `python -m ligand_demo launch` 也支持 `--mock` 参数。

**模型身份**：说“你是哪个模型”，可查看请求模型名及服务端实际返回名；标题同步显示，鼠标悬停可查看返回的指纹。没有具体版本时不会推测。

对话框支持停止、清屏、全屏；拖动左边缘调整宽度。更新代码后重启服务并刷新页面；旧对话有错误自述或 DSML 标记时先清屏。

## 附：交给编程智能体执行

用 DeepSeek 或其他编程智能体（harness）接手时，可以把下面这段原样贴给它：

> 在 `demo_app` 目录下：
> 1. 运行 `python --version`，确认 ≥ 3.9；有 conda 就 `conda env create -f environment.yml` 并激活 `dg_demo`，否则 `pip install -e .`（可选；要 RDKit 用 `.[rdkit]`）。
> 2. 运行 `python -m ligand_demo check`，输出必须以"全部通过"结尾、退出码为 0；有失败项就按失败说明处理。
> 3. 运行 `python -m ligand_demo`（长期运行，放到后台或单独的终端），打开 http://127.0.0.1:8000/ 确认页面加载。
> 4. 不要修改 `web/data/`（预计算数据），不要创建或提交 `config.json`，不要把 `host` 改成 `0.0.0.0`。

## 常见问题

| 现象 | 处理 |
|---|---|
| `python` 不是命令 / 版本低于 3.9 | 试 `python3` 或 `py -3`；或用方案 A 的 conda 环境 |
| 页面显示"初始化失败" | 必须先启动服务（`python -m ligand_demo` 或双击 bat）再打开页面，不能直接双击 `index.html` |
| 端口被占用（`Address already in use` / `WinError 10048`） | `python -m ligand_demo --port 8010` |
| 状态显示"DeepSeek 未连通" | 在「设置」里点「测试连接」：检查网络、接口地址和 key |
| 回答在句中被截断，气泡下有提示 | 在 `config.json` 里调大 `max_tokens`（默认 4000） |
| 换了一种 SMILES 写法就匹配不上 | 没装 RDKit，见第 2 节；或直接输入编号如 `L19` |
| Windows 终端里中文乱码 | 用 `python -X utf8 -m ligand_demo` 启动 |

## 注意

- 服务没有鉴权，默认只监听本机。**不要**把 `host` 改成 `0.0.0.0` 放到公网。
- `config.json` 里是明文 key，**不要提交到 git、不要打包发给别人**。
- 要改什么去哪里：讲解内容在 `prompts/`，DeepSeek 调用在 `src/ligand_demo/llm/deepseek.py`，提示词拼装在 `src/ligand_demo/prompts.py` 的 `build_messages`，界面在 `web/app.js`。完整说明见 `README.md`。


### 依赖下载源

项目依赖统一使用 USTC：pip 使用 `https://mirrors.ustc.edu.cn/pypi/simple`，conda 使用 `https://mirrors.ustc.edu.cn/anaconda/cloud/conda-forge` 并禁用默认频道。启动器和 environment.yml 均已配置，无需修改系统全局源。Python 本体的安装引导仍打开 python.org；这与 pip/conda 包源不同。


### 选择自己的 Python（Windows）

双击 `start_demo.bat` 自动探测：已保存的解释器 → 项目 `.venv` → 当前激活的 conda/venv → PATH / py 启动器 → 常见 Miniforge、Miniconda、Anaconda 及其环境 → Python 安装目录。已有解释器直接启动，不强制安装依赖，也不改动该环境。

双击 `choose_python.bat`（或运行 `start_demo.bat --choose-python`）可重新选择：输入列表编号，或粘贴 `python.exe` 完整路径。路径保存到仅本机使用、Git 忽略的 `.python-path`；无效路径或低于 Python 3.9 会要求重新输入。没有 Python 时同样提供路径输入入口，输入 D 打开下载页，安装后重试；Q 退出。

需要规范化 SMILES 匹配时，可自行用选定解释器运行 `"解释器路径" -m pip install -e ".[rdkit]" -i https://mirrors.ustc.edu.cn/pypi/simple`（PowerShell 在带引号路径前加 `&`）。不装 RDKit 也能按编号、名称或规范字符串演示。`start_demo.bat --mock` 现在可直接启动模拟模式。
