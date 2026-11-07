# 配体取代 ΔG 智能体 Demo

## 网页布局与功能

```text
┌──────────────────────────────────────────────────────────────────────────┐
│ 配体取代 ΔG 智能体    模型状态 / 设置 / 深浅色 / 重新开始                  │
├────────────────────────────────────┬─────────────────────────────────────┤
│ 左侧：七步工作流程                  │ 右侧：智能体对话                     │
│ ① 输入配体 → ② 选择离子            │ 描述配位需求，推荐 3～4 个候选        │
│ → ③ 构建模型 → ④ 计算方案          │ 用编号、名称或上下文指定配体         │
│ → ⑤ 执行计算 → ⑥ 结果解析          │ 选择金属、推进步骤、解释计算结果     │
│ → ⑦ 导出报告                       │                                     │
│                                    │ “我会……”：一句话说明操作计划       │
│ SMILES / 编号识别、42 配体下拉菜单  │ 工具调用记录：可展开查看参数与回执   │
│ 取代反应式、二维结构、可旋转三维图   │ 每次操作后简述实际结果               │
│ 计算方案、日志、ΔG 与排名、报告     │ 输入框 / 发送 / 停止 / 清屏 / 全屏  │
├────────────────────────────────────┴─────────────────────────────────────┤
│ 可拖动对话栏左边缘调整宽度；按钮、下拉菜单和聊天共用业务动作              │
└──────────────────────────────────────────────────────────────────────────┘
```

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

**第一次用先看 [QUICKSTART.md](QUICKSTART.md)**。Windows 下最省事：**完整解压**后双击 `start_demo.bat`，它会建环境、起服务并自动打开浏览器。

预置数据：42 个配体 × 5 种离子（Eu³⁺、Am³⁺、UO₂²⁺、NpO₂⁺、Pu⁴⁺）= 210 个体系，取自 `ORCA_calculations/rough_ligands`。水用本级别的 `H2O_free`。

## 启动

Windows 推荐直接双击 `start_demo.bat`（首次会装环境，之后秒开）。手动方式：

```bash
python server.py                        # 浏览器打开 http://127.0.0.1:8000/
python server.py --offline              # 强制离线讲解（演示现场无网时）
python server.py --mock                 # 模拟模型：不需要密钥，演示和学习 tool call 全流程
```

**填 API Key**：页面右上角点「设置」，填接口地址、模型和 API Key，可以先点「测试连接」再保存。勾选「保存到 config.json」时写进 `config.json`，下次启动仍有效；不勾选则只在本次运行有效。密钥留空表示不修改原密钥，「清除密钥」改回离线模式。也可以直接手写 `config.json`（字段同 `config.example.json`）。

设置只能在运行服务的那台电脑上修改（只接受来自 127.0.0.1 的请求），浏览器端只能看到掩码后的密钥。

server.py 只用标准库，Python 3.9+ 即可。所在环境如果有 RDKit（如 `chem_env`），SMILES 匹配会先规范化再比 InChIKey，任何写法都能认出来；没有 RDKit 时只认规范 SMILES 字符串、编号（`L19`）和名称。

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

```text
demo_app/
├── start_demo.bat         Windows 一键启动（检查 Python → 建 .venv → 起服务 → 开浏览器）
├── launcher.py          上面那个 bat 的实际逻辑（跨平台，也可手动 python launcher.py）
├── server.py            静态文件 + /api/match + /api/chat（流式转发）+ /api/status + /api/config（页面设置）
├── mock_llm.py          模拟模型（--mock）：用规则冒充 DeepSeek，输入输出格式与真模型相同
├── tool_markup.py       兜底：DeepSeek 把工具调用写进正文（<｜DSML｜…> 标记）时，截下并转换成 tool_calls
├── build_data.py        rough_ligands 的 CSV/.out/xyz → web/data/*.json（需 RDKit）
├── config.example.json
├── selftest.py          环境自检：临时起服务，检查数据、页面、接口，配了 key 时测一次 DeepSeek
├── requirements.txt     pip 依赖（只有可选的 rdkit，版本固定）
├── environment.yml      conda 环境 dg_demo（Python 3.10 + rdkit，与开发机一致）
├── QUICKSTART.md        快速上手
├── prompts/
│   ├── system.md        角色、口径、禁止编造数值；方法要点（由 skills/docs 改写）
│   ├── step1..7.md      每步讲解要点
│   └── fallback_*.md    离线兜底文本，{{ligand.id}} 等占位符由前端状态填入
├── docs/HOW_TOOL_CALL_WORKS.md  tool call 原理、真实消息示例、阅读顺序、加新工具的步骤
├── tests/               node tests/chat-selection.cjs；python tests/tool-call-server.py；python tests/tool-markup.py
└── web/
    ├── index.html  app.js  style.css
    ├── agent/           tool call：agent-loop.js（核心循环）、tool-schemas.js（工具说明书）、
    │                    tool-executor.js（校验并执行）、model-client.js（请求 /api/chat）
    ├── vendor/          3Dmol.js 2.5.5、smiles-drawer 2.1.7（本地，含许可证）
    └── data/            ligands.json、metals.json、water.json、systems/<金属>_<配体>.json
```

对话框：回答按 Markdown 渲染（`web/markdown.js`，离线、先整体转义，模型输出的 HTML 不会执行）。右上角「清屏」「全屏/还原」（Esc 也可还原），左边缘拖动改宽（双击恢复默认，宽度会记住），生成中可点「停止」。

设计原则：**前端掌控流程，模型讲解并通过工具调用操作界面**。每步完成后，前端把当前状态（配体、离子、提取出的数值）发给 `/api/chat`，模型据此生成讲解。用户在对话框里提出操作要求时（“希望多齿、有硫配位”“那就第一个”“下一步”），模型只能请求调用四个工具（`search_ligands`、`select_ligand`、`select_metal`、`advance_step`），由前端校验后执行，执行成功后模型才确认。按钮、下拉菜单和聊天共用同一套业务动作。离线时退回正则识别简单指令。详见 [docs/HOW_TOOL_CALL_WORKS.md](docs/HOW_TOOL_CALL_WORKS.md)。

## 重建数据

源数据变了（补算、换水、加配体）后：

```bash
conda run -n chem_env python -X utf8 build_data.py --check
```

`--check` 先用旧的替代水逐行复算 `reaction_dG.csv`，210 行全部逐位一致才写文件。之后改用本级别的水重算 ΔG，并在每种金属内重排名次（换水后有 14 个体系的名次与 CSV 不同）。每个体系 JSON 同时保留替代水的结果（`reaction_fallback_water`、`rank_in_metal_fallback_water`）以便对照。

**新增预置体系**：在 rough_ligands 里把计算做完，跑一遍它的汇总脚本让 `reaction_dG.csv` 出现新行，再重跑 build_data.py。

## 已知限制

- 名次只在 42 个预置配体内比较，不代表全部可能的配体。
- 第 5 步的日志是从真实 `.out` 中按固定模式挑出的关键行，按开头和结尾截取，中间省略。
- 报告用浏览器的"打印 / 另存为 PDF"生成，不依赖额外库。
