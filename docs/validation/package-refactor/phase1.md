# 阶段 1：包骨架、配置与目录

## 起点

- 从 `0f23918` 创建 `refactor/package`，起始工作区干净。
- `git merge-base --is-ancestor 5821ceb 0f23918`：退出码 0。
- `git merge-base --is-ancestor 5f608c9 0f23918`：退出码 0，包含 DSML V4.1 修复。
- 修改源码前保存 `baseline-tests.txt` 和 `baseline-http.json`。

## 实现

- 新增 src/ligand_demo 包、pyproject 项目元数据及 dev/rdkit 可选依赖组。
- 新增 frozen Settings，集中默认值、配置覆盖、中文校验、密钥脱敏及页面设置写回。
- 新增 Catalog，加载配体目录，按编号查询，按需读取离子目录。
- server.py 通过 src 路径直接导入，不安装本项目。
- 为避免为旧测试保留全局状态，提前将使用配置/目录/响应缓存的函数收进 Application 实例；阶段 2 再按既定顺序逐个抽出目标模块。
- 服务器持有 Application，配置更新整体替换实例；每个请求固定快照；配置测试使用临时实例。客户端本身将在阶段 2 抽出。
- 默认值和 config.example.json 的模型按用户最新要求改为 deepseek-flash；已有 config.json 不修改，显式模型配置仍优先。
- launcher、环境文件及 requirements 暂不修改；阶段 3 删除 requirements 时同步处理 launcher 的安装路径及时间戳检查。

## 测试文件逐项变化

- tests/tool-call-server.py：用 Application(Settings(...)) 替代模块级配置初始化；测试地址改成合法的 http://test；响应缓存和历史长度设置改为实例属性；用 dataclasses.replace 更新 Settings。所有断言文本原样保留。
- tests/live-deepseek-smoke.py：初始化改为 load_settings + Application，密钥检查读取 Settings；旧流方法暂时保留在实例上，统一流接口留待阶段 2。此手动联网检查未运行。
- tests/package-config.py（新增）：覆盖配置优先级、非法值、冻结与脱敏、密钥清除/不修改、保留未知字段、目录加载、实例隔离，以及 HTTP 临时探活、仅内存更新、文件写回。
- tests/tool-markup.py、tests/chat-selection.cjs、tests/tool-call-actions.cjs、tests/agent-loop.cjs、tests/v41-validation.txt：无修改。

## 验证

- Python 3.14.8，无 RDKit：两项已有 Python 回归、新配置回归、自检全部通过。
- Python 3.10.22，RDKit 2026.03.6：上述全部通过。
- Node 三项测试全部通过，包括 agent-loop.cjs。
- 自检与 HTTP 基准使用 config.example.json；回归子进程移除 DEEPSEEK_API_KEY，模型联网由本地 FakeDeepSeek 替代，未调用真实 API。
- curl 对 offline/mock 的 /api/status 和 /api/chat（自动讲解、用户工具请求）逐项比较；完整 SSE 分段一致，唯一差异为已授权默认模型变更。
- 已逐条比较原有 Python assert 源文本，完全一致；新增包和 server.py 通过 Python 3.9 语法解析，但未实际运行 Python 3.9。
- 详细输出见 phase1-tests.txt、phase1-http.json；基准文件保留旧默认模型，不回写基准。
- git check-ignore config.json 返回 config.json；git ls-files config.json 为空。
- web/、prompts/、数据文件没有改动。未重建数据、未安装依赖、未变更客户解释器环境。

## 已知问题与后续边界

- build_data --check 会先写出部分数据，本次不修复。
- 原默认模型 deepseek-chat 可能被弃用：按用户要求默认已改为 deepseek-flash；已有用户配置中的模型不自动迁移，模型可用性未联网验证。
- 阶段 2 再拆 matching、prompts、llm、chat、http_server，替换 meta 输出参数及统一日志。
- 阶段 3 再并入启动器、自检和构建数据入口；保留根目录 server.py 转发，并采用 src 路径直接运行，项目自身不进行首次安装。
- 阶段 4 再接入 pytest、ruff、mypy 配置与主文档更新。

阶段 1 结束后等待用户确认，不继续阶段 2。
