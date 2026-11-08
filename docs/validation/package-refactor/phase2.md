# 阶段 2：拆分 server.py

## 完成范围

按 matching → prompts → llm/dsml → llm/mock → llm/deepseek → chat → http_server 顺序迁移；每个步骤均在全套测试通过后单独提交。

| 步骤 | 提交 | 结果 |
|---|---|---|
| matching | 859b151 | 编号、名称和可选 RDKit 匹配接收 Catalog |
| prompts | 4549457 | 提示词与历史整理保留为函数，显式接收目录和运行信息 |
| DSML | 2bb0ddd | 迁入 llm/dsml，解析规则和原注释保留，调用编号改为实例状态 |
| mock | 7dc5ff9 | MockClient 接收 Settings，新增公共流协议与结果对象 |
| DeepSeek | 3a3c842 | DeepSeekClient 统一流接口，独立持有响应身份和 DSML 状态 |
| chat | 002e4c9 | ChatService 返回事件迭代器，可脱离 HTTP 测试 |
| HTTP | 本汇报所在提交 | Handler 仅路由、解析、调用服务和写响应；DemoHTTPServer 持有运行时容器及配置更新锁 |

根目录 server.py 暂只保留启动参数解析和服务装配，通过 src 路径加载，不安装项目。阶段 3 再将入口迁入 cli.py 并缩成纯转发文件。没有提前改启动脚本或删除 requirements.txt。

## 流接口与依赖

两个模型客户端都提供 `stream(messages, tools, tool_choice) -> TextStream`、`reachable()` 和 `runtime_info()`，并符合 LLMClient Protocol。

```python
with client.stream(messages, tools, tool_choice) as stream:
    for delta in stream:
        ...
    result = stream.result
```

StreamResult 包含 tool_calls、reasoning_content、finish_reason、markup_stats、runtime。正常耗尽后才可读取结果；失败或提前关闭不发布完整结果。上下文管理器关闭底层生成器与连接。公开接口不再使用 meta 输出参数。

依赖为入口 → http_server → chat → prompts/llm，目录、匹配和配置作为下层模块。AST 检查未发现循环依赖；包内不导入根目录 server；llm 不依赖本项目 HTTP 层。图记录在 phase2-dependencies.json。

运行时容器持有 Settings、Catalog、ChatService 和客户端；配置更新整体替换，请求固定快照。配置测试通过临时实例探活，不修改共享状态。

新迁移的服务日志改用 logging，保留原日志正文。统一格式暂放根目录启动入口，阶段 3 一并迁入 cli.py。根目录其余脚本的 print 随各脚本在阶段 3 迁移时处理。

## 测试文件逐项变动

- tests/tool-call-server.py：响应身份测试直接创建 DeepSeekClient；历史截断改为调用 prompts.trim_history(hist, limit=3)；导入从包读取，现有全部断言原样保留。
- tests/tool-markup.py：加入 src 路径，将 tool_markup 导入改为 ligand_demo.llm.dsml，全部断言原样保留。
- tests/live-deepseek-smoke.py：改用包内配置与 DeepSeekClient，使用流上下文管理器，把 stream.result 转为字典供原统计代码读取。仅适配，未运行真实 API。
- tests/package-config.py：导入包内配置与 HTTP 容器，响应缓存初始化路径改为客户端实例，服务器由 DemoHTTPServer 构造；阶段 1 的全部断言原样保留。
- tests/model-stream.py（新增）：验证结果读取时机、异常传播、提前关闭、连接释放、响应身份、reasoning_content 和 finish_reason。
- tests/chat-service.py（新增）：无 HTTP 对比 offline/mock 基准，并测试工具事件、截断标志、部分正文后的错误兜底及提前结束的流清理。
- 三个 Node 测试及 tests/v41-validation.txt 没有修改。
- selftest.py：仅将 mock 和 DSML 的文件存在检查指向包内新位置，原检查文案与其他行为保留。

## 验证结果

每步记录保存在 phase2-checks.json：

- Python 3.14.8（无 RDKit）与 Python 3.10.22 / RDKit 2026.03.6：所有本地 Python 回归和示例配置自检通过。
- node tests/chat-selection.cjs、tool-call-actions.cjs、agent-loop.cjs 全部通过。
- curl 启动 offline/mock，比较 /api/status 及自动讲解、用户工具请求的 /api/chat，和阶段 1 基准完全一致，包括 SSE 分段及字段。
- 逐条比较阶段 1 已有 Python assert 源文本，完全一致。
- 包源码与启动入口通过 Python 3.9 语法解析；未实际执行 Python 3.9。
- 本地回归隔离 DEEPSEEK_API_KEY；自检与 HTTP 基准使用 config.example.json；模型请求由本地 FakeDeepSeek 替代，未调用真实模型。
- web/、prompts/ 与数据零改动；未修改用户 config.json，未安装任何依赖，未重建数据。

## 已知问题与后续

- build_data --check 会先写出部分数据，仍未修改。
- 原默认模型 deepseek-chat 可能被弃用；阶段 1 已按要求将默认改为 deepseek-flash，已有用户配置不自动迁移，未联网验证模型可用性。
- Windows 实际双击启动验证留在阶段 3；当前未提前声明已通过。
- 阶段 3 完成 CLI、自检与数据构建入口、启动脚本和环境依赖迁移；阶段 4 配置 pytest/ruff/mypy 并更新主要学习文档。

阶段 2 到此停止，等待确认后继续阶段 3。
