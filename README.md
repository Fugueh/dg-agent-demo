# 配体取代 ΔG 智能体 Demo

## 网页布局与功能

![网页布局与功能：真实页面截图上的编号框选及图内说明](docs/images/web-layout-annotated.png)

上图以结果解析页面为例，按 1–6 标出全局设置、七步流程、工作区、智能体对话、输入区和布局调整。

左侧展示所选体系与结果，右侧通过 `search_ligands`、`select_ligand`、`select_metal`、`advance_step` 四个工具操作流程。推荐只列候选，明确选择后才更新界面；步骤条件不满足时会说明原因。公式随左侧面板宽度缩放。

## 示例提问

| 想做什么 | 可以这样说 |
|---|---|
| 按配位需求推荐 | 希望多齿、有硫配位，推荐 3～4 个配体。 |
| 排除某类给体 | 推荐三齿、氧配位的配体，不要硫配位。 |
| 从候选中选择 | 那就第一个。 |
| 指定编号 | 选择 L06。 |
| 选择金属 | 用 Eu³⁺ 作为金属离子。 |
| 推进流程 | 下一步。 |
| 授权代选与多步操作 | 随便选一个配体和一个金属，按顺序跑流程。 |
| 理解方法 | 为什么几何优化和单点能使用不同的计算级别？ |
| 理解结果 | 当前体系的 ΔG 是多少？它的正负说明什么？ |
| 查询模型身份 | 你是哪个模型？ |

连续操作最多执行四轮工具调用，达到上限会提示暂停，可以说“继续”；计算日志回放未完成时不能提前进入结果解析。自由表达需要在线模型；`--mock` 只支持有限的固定表达，离线模式只识别部分明确指令。启用 RDKit 时还支持规范化 SMILES 匹配。

## 演示说明

给甲方演示用：左栏 7 步流程，右栏 DeepSeek 对话框同步讲解。**不做真实计算**，"执行计算"一步回放并载入预计算的 ORCA 结果。

**第一次用先看 [QUICKSTART.md](QUICKSTART.md)**。Windows 下最省事：**完整解压**后双击 `start_demo.bat`，它会检测解释器、起服务并自动打开浏览器。

预置数据：42 个配体 × 5 种离子（Eu³⁺、Am³⁺、UO₂²⁺、NpO₂⁺、Pu⁴⁺）= 210 个体系，取自 `ORCA_calculations/rough_ligands`。水用本级别的 `H2O_free`。

## 启动

Windows 推荐直接双击 `start_demo.bat`（直接复用检测到的解释器）。手动方式（已 `pip install -e .` 或激活了 `dg_demo` 环境）：

```bash
python -m ligand_demo                   # 等同 serve；浏览器打开 http://127.0.0.1:8000/
python -m ligand_demo --offline         # 强制离线讲解（演示现场无网时）
python -m ligand_demo --mock            # 模拟模型：不需要密钥，演示和学习 tool call 全流程
```

不想安装本项目时，用根目录的兼容入口，参数完全相同：`python server.py [--offline | --mock]`。安装后也可以用 `ligand-demo` 命令代替 `python -m ligand_demo`。

**填 API Key**：页面右上角点「设置」，填接口地址、模型和 API Key，可以先点「测试连接」再保存。勾选「保存到 config.json」时写进 `config.json`，下次启动仍有效；不勾选则只在本次运行有效。密钥留空表示不修改原密钥，「清除密钥」改回离线模式。也可以直接手写 `config.json`（字段同 `config.example.json`）。

设置只能在运行服务的那台电脑上修改（只接受来自 127.0.0.1 的请求），浏览器端只能看到掩码后的密钥。

后端（`src/ligand_demo/`）只用标准库，Python 3.9+ 即可。所在环境如果有 RDKit（如 `chem_env`），SMILES 匹配会先规范化再比 InChIKey，用于识别等价的结构写法；没有 RDKit 时只认规范 SMILES 字符串、编号（`L19`）和名称。

### 启动入口与运行模式

`start_demo.bat` 通过 `start_demo.ps1` 定位或选择 Python，再运行 `python -m ligand_demo launch --no-venv`（源码经 `PYTHONPATH=src` 加载，不往该解释器里安装任何东西），选择空闲端口并打开浏览器。不带 `--no-venv` 运行 `python -m ligand_demo launch` 则会创建或复用项目 `.venv`，并按 `pyproject.toml` 的 `rdkit` 可选依赖组尝试安装 RDKit，失败也照常启动。它不运行 ORCA。关闭终端或按 Ctrl+C 停止服务。

| 模式 | 启动方式 | 对话能力 |
|---|---|---|
| 在线 | `python -m ligand_demo`，配置接口与 Key | 模型讲解并请求工具操作 |
| 离线 | `python -m ligand_demo --offline` | 预写讲解与部分明确指令；按钮流程可用 |
| 模拟 | `python -m ligand_demo --mock` | 规则模拟工具调用，支持有限固定表达，不用 Key |

`serve`（默认子命令）不会自动打开浏览器；自动打开请运行 `python -m ligand_demo launch` 或双击 bat，二者都支持转发 `--offline`、`--mock`、`--port`。

| 子命令 | 作用 |
|---|---|
| `serve`（默认） | 起 HTTP 服务；参数 `--config`、`--port`、`--host`、`--offline`、`--mock` |
| `launch` | 一键启动：选解释器、选端口、起 `serve`、开浏览器；额外参数 `--no-venv`、`--no-browser` |
| `check` | 环境自检（原 `selftest.py`） |
| `build-data` | 重建 `web/data/`（原 `build_data.py`，需 RDKit） |

### 模型信息与操作反馈

执行操作前先简述“我会……”，每次工具完成后用一句话说明结果；工具操作结束不再自动追加长篇方法讲解。工具轮数用尽时直接暂停，不发起额外收尾请求。

模型名来自配置请求名与服务端返回的 `model`，标题显示不同名称的组合；返回的 `system_fingerprint` 可悬停查看。模型身份问答读取运行信息，不把别名猜成具体版本。响应尚未返回具体名称时，仅报告已知的请求名。切换配置后不会沿用不匹配的缓存。

## 配置（config.json）

| 字段 | 说明 |
|---|---|
| `base_url` | OpenAI 兼容接口地址。DeepSeek 官方为 `https://api.deepseek.com`；甲方内网部署时改成内网地址 |
| `model` | 默认 `deepseek-chat` |
| `api_key` | 只留在后端，不会发到浏览器。空着即离线模式 |
| `timeout_s`、`temperature`、`max_tokens` | 调用参数。`max_tokens` 默认 4000：推理型模型（如 deepseek-flash）的思考过程也算在里面，设小了回答会在句中被截断，气泡下会提示 |
| `offline_only` | `true` 时不调用模型 |
| `host`、`port` | 默认 `127.0.0.1:8000` |

**安全提示**：服务没有鉴权，默认只监听本机。不要把 `host` 改成 `0.0.0.0` 暴露到公网，否则任何人都能用你的 api_key 调模型。`config.json` 里是明文密钥，**打包发给别人前删掉它**。

DeepSeek 不可达（断网、地址错、密钥错）时，每一步自动改用 `prompts/fallback_step*.md` 的预写讲解，气泡下标"离线讲解"，流程不受影响。右上角的状态标签会显示"离线模式"或"未连通"。

## 结构

后端各模块的职责与依赖方向见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)。

```text
demo_app/
├── start_demo.bat         Windows 一键启动（经 start_demo.ps1 检测/选择 Python → launch）
├── choose_python.bat      重新选择解释器后再启动
├── server.py              兼容入口：转发给 ligand_demo.cli，保留 python server.py 用法
├── pyproject.toml         包元数据、可选依赖（rdkit、dev）、pytest/ruff/mypy 配置；依赖只在这里声明
├── src/ligand_demo/
│   ├── cli.py             子命令 serve / launch / check / build-data
│   ├── launcher.py        launch：选端口、可选 .venv、起服务、开浏览器
│   ├── config.py          Settings：默认值 < config.json < 环境变量 < 命令行
│   ├── catalog.py  matching.py   配体/离子数据与 SMILES、编号、名称匹配（RDKit 可选）
│   ├── prompts.py         系统提示词、answer_mode、历史截断与消息整理
│   ├── llm/               base.py（LLMClient 协议）、deepseek.py、mock.py（--mock）、dsml.py（DSML 兜底）
│   ├── chat.py            ChatService：选客户端、兜底、产出事件
│   ├── http_server.py     路由、JSON、SSE；/api/match、/api/chat、/api/status、/api/config
│   ├── selfcheck.py       check 子命令：临时起服务，检查数据、页面、接口，配了 key 时测一次 DeepSeek
│   └── build_data.py      build-data 子命令：rough_ligands 的 CSV/.out/xyz → web/data/*.json
├── config.example.json
├── environment.yml        conda 环境 dg_demo（Python 3.10；pip 段安装 -e .[dev,rdkit]）
├── QUICKSTART.md          快速上手
├── prompts/
│   ├── system.md        角色、口径、禁止编造数值；方法要点（由 skills/docs 改写）
│   ├── step1..7.md      每步讲解要点
│   └── fallback_*.md    离线兜底文本，{{ligand.id}} 等占位符由前端状态填入
├── docs/HOW_TOOL_CALL_WORKS.md  tool call 原理、真实消息示例、阅读顺序、加新工具的步骤
├── docs/ARCHITECTURE.md   后端模块关系、依赖方向、配置加载顺序
├── tests/                 Python 测试脚本（pytest 经 test_scripts.py 统一运行）；Node 测试 *.cjs
└── web/
    ├── index.html  app.js  style.css
    ├── agent/           tool call：agent-loop.js（核心循环）、tool-schemas.js（工具说明书）、
    │                    tool-executor.js（校验并执行）、model-client.js（请求 /api/chat）
    ├── vendor/          3Dmol.js 2.5.5、smiles-drawer 2.1.7（本地，含许可证）
    └── data/            ligands.json、metals.json、water.json、systems/<金属>_<配体>.json
```

对话框：回答按 Markdown 渲染（`web/markdown.js`，离线、先整体转义，模型输出的 HTML 不会执行）。右上角「清屏」「全屏/还原」（Esc 也可还原），左边缘拖动改宽（双击恢复默认，宽度会记住），生成中可点「停止」。

设计原则：**前端掌控流程，模型讲解并通过工具调用操作界面**。每步完成后，前端把当前状态（配体、离子、提取出的数值）发给 `/api/chat`，模型据此生成讲解。用户在对话框里提出操作要求时（“希望多齿、有硫配位”“那就第一个”“下一步”），模型只能请求调用四个工具（`search_ligands`、`select_ligand`、`select_metal`、`advance_step`），由前端校验后执行，执行成功后模型才确认。按钮、下拉菜单和聊天共用同一套业务动作。离线时退回正则识别简单指令。详见 [docs/HOW_TOOL_CALL_WORKS.md](docs/HOW_TOOL_CALL_WORKS.md)。

## 验证与排查

```bash
node tests/chat-selection.cjs
node tests/tool-call-actions.cjs
node tests/agent-loop.cjs
python -m pytest
python -m ligand_demo check --config config.example.json
```

`pytest` 逐个运行 `tests/` 下的 Python 测试脚本；每个脚本也能单独运行，例如 `python tests/tool-call-server.py`。以上使用本地数据和模拟接口。真实模型验收另运行 `python tests/live-deepseek-smoke.py`（或 `LIGAND_DEMO_LIVE=1 python -m pytest`），读取 `config.json`，会消耗 API 额度，工具使用桩实现，不操作页面。

### 开发工具

依赖只在 `pyproject.toml` 声明一份；pytest、ruff、mypy 的配置也写在里面。

```bash
conda env create -f environment.yml && conda activate dg_demo   # 已含 pip install -e .[dev,rdkit]
python -m pytest                 # Python 测试
ruff check .                     # 代码检查（ruff check --fix . 只做安全的自动修复）
ruff format --check .            # 格式检查（目前未统一格式化，见下）
mypy                             # 类型检查，范围与严格度见 pyproject.toml [tool.mypy]
```

未用 conda 时，在任意 Python 3.9+ 的 venv 里 `pip install -e ".[dev]"` 即可（需要 RDKit 再加 `,rdkit`）。

可选：用 uv 管理环境（不是必需的，conda 仍是主要方式）：

```bash
uv venv --python 3.10
uv pip install -e ".[dev,rdkit]" --index-url https://mirrors.ustc.edu.cn/pypi/simple
uv run python -m pytest
```

`ruff format` 会大面积改写现有的紧凑排版，属于纯格式提交，没有放进本次重构；需要时单独执行并提交。

正文工具标记兼容 V4/V4.1 的已知 DSML 写法；完整调用转换后与原生调用去重，残缺调用拒绝执行。未知标记可能原样显示，可根据后端日志排查。参数内容含闭合标签仍有解析歧义，旧历史不追溯清理。更新服务后请刷新页面并清屏重试。

## 重建数据

源数据变了（补算、换水、加配体）后：

```bash
conda run -n dg_demo python -X utf8 -m ligand_demo build-data --check
```

需要装有 RDKit 的环境（`dg_demo`，或任何装了 `.[rdkit]` 的环境）；没有 RDKit 时会直接提示，不会写文件。

`--check` 先用旧的替代水逐行复算 `reaction_dG.csv`，210 行全部逐位一致才写文件。之后改用本级别的水重算 ΔG，并在每种金属内重排名次（换水后有 14 个体系的名次与 CSV 不同）。每个体系 JSON 同时保留替代水的结果（`reaction_fallback_water`、`rank_in_metal_fallback_water`）以便对照。

**新增预置体系**：在 rough_ligands 里把计算做完，跑一遍它的汇总脚本让 `reaction_dG.csv` 出现新行，再重跑 `build-data`。

## 已知限制

- 名次只在 42 个预置配体内比较，不代表全部可能的配体。
- 第 5 步的日志是从真实 `.out` 中按固定模式挑出的关键行，按开头和结尾截取，中间省略。
- 报告用浏览器的"打印 / 另存为 PDF"生成，不依赖额外库。


### 依赖下载源

项目依赖统一使用 USTC：pip 使用 `https://mirrors.ustc.edu.cn/pypi/simple`，conda 使用 `https://mirrors.ustc.edu.cn/anaconda/cloud/conda-forge` 并禁用默认频道。启动器和 environment.yml 均已配置，无需修改系统全局源。Python 本体的安装引导仍打开 python.org；这与 pip/conda 包源不同。


### 选择自己的 Python（Windows）

双击 `start_demo.bat` 自动探测：已保存的解释器 → 项目 `.venv` → 当前激活的 conda/venv → PATH / py 启动器 → 常见 Miniforge、Miniconda、Anaconda 及其环境 → Python 安装目录。已有解释器直接启动，不强制安装依赖，也不改动该环境。

双击 `choose_python.bat`（或运行 `start_demo.bat --choose-python`）可重新选择：输入列表编号，或粘贴 `python.exe` 完整路径。路径保存到仅本机使用、Git 忽略的 `.python-path`；无效路径或低于 Python 3.9 会要求重新输入。没有 Python 时同样提供路径输入入口，输入 D 打开下载页，安装后重试；Q 退出。

需要规范化 SMILES 匹配时，可自行用选定解释器运行 `"解释器路径" -m pip install -e ".[rdkit]" -i https://mirrors.ustc.edu.cn/pypi/simple`（PowerShell 在带引号路径前加 `&`；版本固定在 `pyproject.toml`）。不装 RDKit 也能按编号、名称或规范字符串演示。`start_demo.bat --mock` 现在可直接启动模拟模式。
