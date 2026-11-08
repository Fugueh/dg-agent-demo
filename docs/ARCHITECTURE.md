# 后端架构

后端是 `src/ligand_demo/` 包，只用 Python 标准库（RDKit 可选）。前端 `web/` 和提示词 `prompts/` 留在项目根目录，由配置项 `web_dir`、`prompts_dir`、`data_dir` 定位。tool call 的完整原理见 [HOW_TOOL_CALL_WORKS.md](HOW_TOOL_CALL_WORKS.md)。

## 模块关系

```text
  start_demo.bat → start_demo.ps1 ┐
  python server.py（兼容入口）────┼──► cli.py ──┬── serve ──────► http_server.py ──► chat.py ──┬──► prompts.py
  python -m ligand_demo ──────────┘   (__main__) ├── launch ─► launcher.py               │      ├──► llm/deepseek.py ──► llm/dsml.py
                                                 │            （子进程再跑 serve）       │      ├──► llm/mock.py           │
                                                 ├── check ──► selfcheck.py              │      ├──► llm/base.py ◄─────────┘
                                                 │            （子进程再跑 serve）       │      └──► catalog.py
                                                 └── build-data ► build_data.py          └──► matching.py（/api/match）

  所有模块最终都只依赖 config.py（Settings），config.py 不依赖包内任何模块。
```

## 每个模块做什么

| 模块 | 职责 |
|---|---|
| `cli.py` | 统一入口：配置日志，分派 `serve`（默认）、`launch`、`check`、`build-data`；解析 `--config`、`--port`、`--host`、`--offline`、`--mock` |
| `__main__.py` | 支持 `python -m ligand_demo`，直接交给 `cli.main` |
| `launcher.py` | 一键启动：可选的项目 `.venv`（按 `pyproject.toml` 的 `rdkit` 组安装）、选空闲端口、起 `serve` 子进程、开浏览器 |
| `config.py` | `Settings` 不可变快照：所有配置项的类型和默认值、逐层覆盖、统一校验、脱敏、写回 `config.json` |
| `catalog.py` | 加载并查询配体、离子数据（`web/data/`） |
| `matching.py` | 把用户输入的 SMILES、编号或名称匹配到预置配体；有 RDKit 时先规范化 |
| `prompts.py` | 拼系统提示词、判断本轮问题类型（`answer_mode`）、截断历史、把前端历史整理成 API 消息 |
| `llm/base.py` | `LLMClient` 协议和 `TextStream`：迭代得到逐段正文，迭代完读 `.result`（`tool_calls`、`reasoning_content`、`finish_reason`） |
| `llm/deepseek.py` | `DeepSeekClient`：流式请求、按 `index` 拼接 `tool_calls`、收集 `reasoning_content` |
| `llm/dsml.py` | DSML 兜底：模型把工具调用写进正文时截下并转换，和原生调用去重 |
| `llm/mock.py` | `MockClient`（`--mock`）：用规则冒充模型，接口与 `DeepSeekClient` 相同 |
| `chat.py` | `ChatService`：选客户端、判断何时改用离线兜底文本、产出 `/api/chat` 的事件序列；不接触 HTTP |
| `http_server.py` | `Application` 装配 Settings、Catalog、ChatService；`Handler` 只做路由、解析 JSON、写 JSON 和 SSE |
| `selfcheck.py` | `check` 子命令：检查数据文件，临时起一个服务逐项测接口 |
| `build_data.py` | `build-data` 子命令：把 rough_ligands 的计算结果整理成 `web/data/*.json`（需 RDKit，延迟导入） |

## 依赖方向

```text
cli → http_server → chat → (prompts, llm, catalog, matching) → config
```

- 只能从左往右 import，下层不 import 上层，模块之间没有循环依赖。
- `llm/` 只依赖 `config` 和自身，不 import 任何 HTTP 相关代码；`chat.py` 也不碰 HTTP，所以可以不起服务器直接测试（`tests/chat-service.py`）。
- 依赖（Settings、Catalog、ChatService）通过 `DemoHTTPServer` 实例注入 `Handler`，没有模块级全局状态。页面修改设置时整体换一个新的 `Application`，正在处理的请求继续用旧快照。
- `launcher.py`、`selfcheck.py` 不 import 服务代码，而是在子进程里运行 `python -m ligand_demo serve`，子进程通过 `PYTHONPATH=src` 加载源码，所以不需要把本项目安装进解释器。
- RDKit 只在 `matching.py`（可选）和 `build_data.py`（函数内导入）里使用；没有 RDKit 也能看帮助、启动服务、跑自检。

## 配置加载顺序

`load_settings(config_path, cli_overrides)` 按下面的顺序逐层覆盖，后面的优先：

1. `Settings` 里写的默认值（唯一一处默认值）；
2. `config.json`（路径由 `--config` 指定，默认项目根目录；不存在就跳过）；
3. 环境变量 `DEEPSEEK_API_KEY`；
4. 命令行参数 `--host`、`--port`、`--offline`、`--mock`。

合并完成后统一校验（端口范围、URL 格式、数值区间），出错时给出中文提示并退出。`api_key` 不出现在 `repr` 和日志里，`/api/config` 只返回掩码。页面「设置」保存时只写回可编辑的字段（`base_url`、`model`、`api_key`、`offline_only`），行为与重构前一致。

依赖声明只有 `pyproject.toml` 一份：运行时无第三方依赖，`rdkit` 和 `dev`（pytest、ruff、mypy）是可选组；`environment.yml` 只管 Python 版本，再 `pip install -e .[dev,rdkit]`。
