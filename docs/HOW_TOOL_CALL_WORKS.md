# 这个 Demo 里的 tool call 是怎么工作的

写给没接触过 agent 的人。读完这份文档，再按推荐顺序读代码，就能看懂整个链路。

## 一句话原理

**模型只写“请求单”，程序负责执行。** 模型不会、也不能直接点按钮或改界面。它能做的只是在回复里写一张 JSON 请求单：“请调用 `select_ligand`，参数是 `L06`”。程序检查这张单子，确认合法后真的去选中 L06，再把执行结果交回模型，模型最后才对用户说“已选择 L06”。

所以不会再出现“嘴上说选了，界面没动”：界面变没变，以程序执行的结果为准。

## 先跑起来看看

不需要 API key：

```bash
python -m ligand_demo --mock   # 用“模拟模型”代替 DeepSeek，浏览器打开 http://127.0.0.1:8000/
                               # 没装本项目时用等价的 python server.py --mock
```

在右侧对话框依次输入：

1. `希望多齿、有硫配位`：模型调用 `search_ligands`，列出候选，**界面不变**
2. `那就第一个`：模型调用 `select_ligand`，左侧真的选中了配体，随后自动讲解第 1 步
3. `下一步`：没选离子，`advance_step` 返回失败，模型如实说明原因
4. `选 Eu`：然后再说 `下一步`
5. `选择 L99`：参数校验失败（目录里没有 L99），界面不变

对话框里每条“调用工具 …”都可以点开，里面是模型发出的请求单和程序返回的结果。

模拟模型只认得这几种固定说法。填好 DeepSeek 的 key、去掉 `--mock` 之后，同样的代码由真模型驱动，可以自由表达。

## 五个步骤，各在哪个文件

```text
 用户              浏览器（web/）                          后端 src/ligand_demo/     DeepSeek
  │  “那就第一个”      │                                        │                         │
  ├──────────────────►│ ① agent-loop.js 把 messages + 工具说明书 ├──────────────────────────►│
  │                   │    （tool-schemas.js）发出去             │  拼系统提示词、转发        │
  │                   │                                        │                         │ 模型决定调工具
  │                   │◄─────────────────────────────────────── ② tool_calls（拼好的请求单）◄┤
  │                   │ ③ tool-executor.js 校验 → app.js 的业务动作真正执行，界面变化          │
  │                   │ ④ 结果以 role:"tool" 追加进 messages，再发一次 ────────────────────►│
  │                   │◄───────────────────────────────────────── ⑤ “已选择 L11。” ◄────────┤
  │◄──────────────────┤ 回合结束；界面变了，触发该步骤的自动讲解                               │
```

| 步骤 | 做什么 | 代码位置 |
|---|---|---|
| ① 发请求 | 把完整对话历史和工具说明书发给模型 | `web/agent/agent-loop.js`、`web/agent/model-client.js` |
| ② 收请求单 | 模型返回 `tool_calls`；流式分片在后端拼完整 | `llm/deepseek.py` 的 `DeepSeekClient`（`stream()` 返回流对象，迭代完读 `.result.tool_calls`） |
| ③ 校验并执行 | 白名单 → 解析 JSON → 按说明书检查参数 → 业务动作 | `web/agent/tool-executor.js` → `web/app.js` 的业务动作层 |
| ④ 交回结果 | `{role:"tool", tool_call_id, content}` 追加进历史，再问一次模型 | `web/agent/agent-loop.js` |
| ⑤ 最终回复 | 模型不再请求工具，给出文字，回合结束 | `web/agent/agent-loop.js` |

## 推荐阅读顺序

1. **`web/agent/agent-loop.js`**：核心循环，不到 100 行，①–⑤ 都标在注释里。读完你就知道 messages 是怎么一步步变长的。
2. **`web/agent/tool-schemas.js`**：模型看到的全部内容。重点看每个 `description` 怎么写“什么时候该用、什么时候不该用”。
3. **`web/agent/tool-executor.js`**：模型的请求在这里被检查。理解为什么失败也要返回结构化结果。
4. **`web/app.js` 的“业务动作层”**（搜 `业务动作层`）：`selectLigand / selectMetal / advanceStep / searchLigands`。按钮、下拉菜单和聊天都调用它们。
5. **后端 `src/ligand_demo/`**：和 DeepSeek 打交道的细节，几个坑都在这里。模块关系见 [ARCHITECTURE.md](ARCHITECTURE.md)。建议按这个顺序：
   1. `chat.py` 的 `ChatService.events()`：一次 `/api/chat` 请求的全部业务逻辑，产出哪些事件；
   2. `prompts.py` 的 `answer_mode()`、`to_api_message()`、`trim_history()`、`build_messages()`：历史怎么整理成 API 消息；
   3. `llm/base.py`：`LLMClient` 接口和 `TextStream`（逐段正文 + 结束后的 `.result`）；
   4. `llm/deepseek.py`：流式请求、按 `index` 拼接 `tool_calls`、收集 `reasoning_content`；
   5. `llm/dsml.py`：正文里的 DSML 工具标记兜底；
   6. `http_server.py`：只把事件写成 SSE，不含业务逻辑。
6. **`src/ligand_demo/llm/mock.py`**：用规则冒充模型。对照它，能看清真模型在“决定调哪个工具”这一步做的事。

## 一次真实对话里，messages 是怎么变长的

下面是 `--mock` 模式下实际记录的对话历史（去掉了无关字段）。**每一轮请求，都把截至当时的整个列表发给模型。**

**用户：“希望多齿、有硫配位”**

```jsonc
// 第 1 轮请求时，历史只有这一条
{"role": "user", "content": "希望多齿、有硫配位"}

// ② 模型回复：不是说话，而是一张请求单。content 是空的
{"role": "assistant", "content": "",
 "tool_calls": [{"id": "call_mock_1", "type": "function",
   "function": {"name": "search_ligands",
                "arguments": "{\"donor_elements\": [\"S\"], \"min_denticity\": 2}"}}]}   // arguments 是字符串！

// ③④ 程序执行搜索，把结果作为 role:"tool" 追加。tool_call_id 对应上面那张请求单
{"role": "tool", "tool_call_id": "call_mock_1",
 "content": "{\"ok\":true,\"total_matched\":3,\"candidates\":[{\"no\":1,\"id\":\"L11\",...},{\"no\":2,\"id\":\"L41\",...},{\"no\":3,\"id\":\"L43\",...}],\"basis\":\"按预置模型的实际配位元素...\",\"state\":{...}}"}

// ⑤ 第 2 轮请求：带着上面三条再问模型。这次模型给出文字，回合结束
{"role": "assistant", "content": "按预置模型的实际配位元素和齿数筛选（不是结合性能排名）：\n1. L11 ...\n2. L41 ...\n3. L43 ..."}
```

**用户：“那就第一个”**

```jsonc
{"role": "user", "content": "那就第一个"}

// 模型能把“第一个”解析成 L11，是因为上面那条 tool 结果还在历史里（no=1 的是 L11）
{"role": "assistant", "content": "",
 "tool_calls": [{"id": "call_mock_2", "type": "function",
   "function": {"name": "select_ligand", "arguments": "{\"ligand_id\": \"L11\"}"}}]}

// 程序真的选中了 L11；结果里附带执行后的界面状态
{"role": "tool", "tool_call_id": "call_mock_2",
 "content": "{\"ok\":true,\"ligand\":{\"id\":\"L11\",...},\"state\":{\"step\":1,\"ligand\":\"L11\",\"metal\":null,...}}"}

// 收到 ok:true 之后，模型才说“已选择”
{"role": "assistant", "content": "已选择 L11（DGA 酸 (S)）。"}
```

随后界面自动讲解第 1 步，这部分和点按钮时的行为一样。

想看自己操作产生的历史：浏览器按 F12 打开控制台，输入 `chat.history`。

## 几个关键设计

**推荐和选择是两个工具。** `search_ligands` 只读，不改界面；`select_ligand` 才会改。说明书里写清了各自什么时候用，模型就不会在用户只想看看时擅自选择。

**按钮和聊天共用一套动作。** 以前“选配体”有两条路径，各写各的；`pickMetal` 直接操作第 2 步面板上的按钮。现在所有入口都调用 `app.js` 业务动作层的同一个函数，条件检查（如 `canAdvance()`）只写一份，模型想绕也绕不过去。

**模型只能做白名单里的四件事。** 不能执行任意 JavaScript，不能跳步。参数用 `enum` 列出真实编号，模型编不出 L99；就算编了，执行器也会拒绝。

**失败要说清原因。** 工具返回 `{ok:false, error:"不能进入下一步：尚未选择金属离子。"}`，而不是 `false`。模型据此能自己纠正，或如实告诉用户。

**每轮都发最新状态。** 工具改了界面之后，下一轮请求里的“当前演示状态”和步骤提示词（`prompts/stepN.md`）都已经是新的。

**有上限、能中断。** 每个回合最多 4 轮工具调用，之后直接显示暂停提示，不再请求模型；用户可以说“继续”。点“停止”后剩下的工具不再执行；点“清屏”后，旧回合的结果直接丢弃（`chat.gen` 变了）。

**离线时退回正则。** 没有模型（离线模式、DeepSeek 连不上）时，`offlineCommand()` 用正则识别“选择 L06”“下一步”这类明确指令，调用的还是同一套业务动作。

## 和 DeepSeek 打交道的坑

| 坑 | 不处理会怎样 | 处理位置 |
|---|---|---|
| 流式模式下 `tool_calls` 分很多片到达，`arguments` 每片只有一小段 | 拿到半截 JSON，解析失败 | `llm/deepseek.py` `DeepSeekClient`：按 `index` 拼接，流结束后放进 `.result`，由 `chat.py` 一次性发给前端 |
| `arguments` 是 JSON **字符串**，不是对象 | 直接当对象用会出错 | `tool-executor.js`：先 `JSON.parse`，失败返回 `ok:false` |
| 带 `tool_calls` 的 assistant 消息必须原样留在历史里 | 下一轮的 tool 消息找不到对应请求单，API 返回 400 | `agent-loop.js` ②；`prompts.py` `to_api_message()` |
| 思考模式（如 `deepseek-flash`）要求带 `tool_calls` 的消息回传 `reasoning_content` | API 返回 400 | `model-client.js` 收下 → `agent-loop.js` 存进历史 → `prompts.py` `to_api_message()` 转发 |
| 截断历史时把 tool 消息和它的请求单切开 | API 返回 400 | `prompts.py` `trim_history()` |
| 工具循环第 2 轮的最后一条消息是 `tool`，不是 `user` | 被误判成“自动讲解”，模型开始讲解步骤 | `prompts.py` `answer_mode()` |
| DeepSeek V4（含 `deepseek-flash`）偶尔把工具调用写成正文里的 `<｜DSML｜tool_calls>…` 标记，而不放进 `tool_calls` 字段 | 用户看到一堆乱码，工具没执行，界面不动 | `llm/dsml.py`（由 `DeepSeekClient` 使用）：流式时扣住标记，闭合后逐个检查；完整的转换成 tool_calls（与原生调用去重）且不显示，残缺的拒绝执行并原样显示；标记前后的正文照常显示 |
| 模型把可选参数填成 `null` | 类型校验误报 | `tool-executor.js` `validateArgs()`：当作没填 |

## 想加一个新工具，要改哪几处

以“回到上一步”（`go_back`）为例：

1. **业务动作**（`web/app.js` 业务动作层）：写 `goBack()`，做条件检查，返回 `{ok, ...}` 或 `{ok:false, error}`。如果界面上也有对应按钮，让按钮也调用它。
2. **说明书**（`web/agent/tool-schemas.js`）：加一项，写清 `description`（什么时候用、什么时候不用）和 `parameters`。
3. **白名单**（`web/agent/tool-executor.js`）：在 `TOOL_IMPLS` 里加 `go_back: () => goBack()`；会改界面的话，同时加进 `UI_CHANGING_TOOLS`。
4. **提示词**（`prompts/system.md`）：如有必要，补一句使用规则。
5. **测试**（`tests/chat-selection.cjs`）：加几条断言。

`agent-loop.js` 和后端 `src/ligand_demo/` 都不用改。循环本身不关心有哪些工具，这就是分层的好处。

## 测试

```bash
node tests/chat-selection.cjs        # 业务动作、离线指令、工具执行器的校验、竞态
python tests/tool-call-server.py     # 后端：用一个假 DeepSeek 检查分片拼接、字段回传、历史截断、--mock
python tests/tool-markup.py          # 正文里的工具调用标记：在所有切分位置上检查截获、拒绝、去重
python tests/chat-service.py         # 不起 HTTP，直接检查 ChatService 产出的事件序列
python -m pytest                     # 一次跑完 tests/ 下全部 Python 测试
```


### V4.1 兼容补充

| 情况 | 处理 |
|---|---|
| V4 的紧邻标签、V4.1 的带空格 DSML 标签和 calls 包装 | 统一解析，兼容竖线变体；孤立闭合标签移除并记录；未知与拒绝的标记按 repr 记录前 200 字符 |
| tool_choice:"none" 的额外收尾请求 | 前端不再发送；最多四轮后本地暂停，保留完整工具回执 |
| 最终文字回复也包含 reasoning_content | done 事件收集，所有对应 assistant 历史消息保存并回传 |

新增测试：`node tests/agent-loop.cjs` 验证上限时没有第五次模型请求。
手动真实接口验收：`python tests/live-deepseek-smoke.py`，会消耗 API 额度；使用桩工具，不修改界面。
已知限制：参数值本身含 DSML 闭合标签时存在语法歧义，本次不处理。旧历史中的 DSML 不追溯清理，请清屏后重试。
