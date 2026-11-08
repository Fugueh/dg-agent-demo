"""Demo 后端：静态文件 + SMILES 匹配 + DeepSeek（OpenAI 兼容）讲解代理。只用标准库。

    python server.py [--config config.json] [--port 8000] [--offline | --mock]

接口：
  GET  /                     web/ 下的静态文件
  POST /api/match            {"query": "<SMILES / L19 / 名称>"} -> {"matched": bool, "ligand_id", "how", ...}
  POST /api/chat             {"step": 1..7, "state": {...}, "messages": [...], "tools"?: [...], "tool_choice"?: "auto|none"}
                             -> text/event-stream
                             事件：{"delta": "..."}                        正文增量
                                   {"tool_calls": [...], "reasoning_content"?}  模型请求调用工具（已拼接完整）
                                   {"done": true, "source": "deepseek|mock|fallback", "error"?}
  GET  /api/status           {"llm": "online|offline|unreachable|mock", "model", "rdkit": bool}

══ 在 tool call 里，这个文件扮演什么角色 ══════════════════════════════════════
  后端只做“转发 + 拼提示词”，不保存对话，也不执行任何工具：
    · 前端把 messages（含 tool_calls / tool 结果）和 tools 说明书发来；
    · 这里拼上系统提示词，转发给 DeepSeek；
    · DeepSeek 流式返回的 tool_calls 是一片一片到的，这里拼完整后一次性发给前端。
  真正执行工具（改界面）的是前端 web/agent/tool-executor.js。
  完整流程见 docs/HOW_TOOL_CALL_WORKS.md。
════════════════════════════════════════════════════════════════════════════

api_key 只留在后端。默认只监听 127.0.0.1，没有鉴权：这是演示用服务，不要暴露到公网。
"""
import argparse, json, re, socket, sys, urllib.error, urllib.request

import mock_llm
import tool_markup
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "src"))
from ligand_demo.config import Settings, load_settings, public_config, update_settings, save_settings
from ligand_demo.catalog import Catalog
from threading import RLock

try:                                          # 有 RDKit（如 chem_env）就做真正的规范化比较
    from rdkit import Chem, RDLogger
    RDLogger.DisableLog("rdApp.*")
except ImportError:
    Chem = None


def norm_text(s):
    return re.sub(r"[\s\-_,()（）]", "", s).lower()


def fill(template, values):
    """{{a.b}} 占位符替换；缺的值写成"—"，不让模型或兜底文本看到裸占位符。"""
    def get(path):
        cur = values
        for part in path.split("."):
            cur = cur.get(part) if isinstance(cur, dict) else None
            if cur is None:
                return "—"
        return f"{cur:.2f}" if isinstance(cur, float) else str(cur)
    return re.sub(r"\{\{\s*([\w.]+)\s*\}\}", lambda m: get(m.group(1)), template)


# 操作求助的关键词：命中才允许给“请点击……”。其余提问按技术解释处理。
OP_WORDS = re.compile(
    r"怎么|如何|在哪|哪里|下一步|接下来|点哪|点击|按钮|操作|继续|卡住|没反应|打不开|"
    r"报错|错误|失败|无法|不了|怎么办|开始计算|导出|打印|全屏|清屏|设置|保存|重新开始|重来")

MODE_GUIDE = {
    "narrate": "【本轮类型：自动讲解】按步骤提示讲解，最后可以用一句话提示下一步。",
    "explain": ("【本轮类型：技术解释】用户只是问一个技术/概念问题，不是让你带他操作。"
                "只回答所问，禁止出现任何操作指令、下一步建议或催促；不要以“请点击……”结尾，"
                "不要出现“下一步”“继续”“接下来您可以”这类话。回答完即止。"),
    "operate": ("【本轮类型：操作求助】用户遇到操作或界面问题。先直接回答问题，再给可执行步骤"
                "（按钮名/位置），最多 4 句；不要重复讲解原理，也不要长篇展开。"),
}


def answer_mode(history):
    """判断这一轮的类型。

    💡 tool call 要点：工具循环的第 2、3 轮，messages 的最后一条是 role="tool"（工具结果），
    不是用户的话。这时仍要按“最近一条用户消息”判断类型，而不能当成自动讲解。
    """
    if not history or history[-1].get("role") not in ("user", "tool"):
        return "narrate"
    last_user = next((m for m in reversed(history) if m.get("role") == "user"), None)
    if last_user is None:
        return "narrate"
    return "operate" if OP_WORDS.search(str(last_user.get("content") or "")) else "explain"


HISTORY_LIMIT = 16          # 只带最近若干条消息，控制长度


def to_api_message(m):
    """把前端的一条历史消息整理成 OpenAI 兼容格式，只保留接口认识的字段。

    💡 tool call 要点：三种消息各有必须原样保留的字段——
      assistant：tool_calls（模型的“请求单”）；思考模式下还有 reasoning_content
      tool     ：tool_call_id（说明这是哪张请求单的回执）
    少了任何一个，下一轮请求都会报错。
    """
    role = m.get("role")
    content = m.get("content")
    content = None if content is None else str(content)[:4000]
    if role == "user":
        return {"role": "user", "content": content or ""}
    if role == "assistant":
        out = {"role": "assistant", "content": content or ""}
        if m.get("tool_calls"):
            out["tool_calls"] = m["tool_calls"]
            # ⚠️ 坑：DeepSeek 思考模式（deepseek-flash / v4 等）要求：
            # 带 tool_calls 的 assistant 消息，必须把它的 reasoning_content 原样回传，否则 400。
        if "reasoning_content" in m:
            out["reasoning_content"] = m["reasoning_content"]
        return out
    if role == "tool":
        return {"role": "tool", "tool_call_id": m.get("tool_call_id"), "content": content or ""}
    return None


TOOL_GUIDE = ("【本轮可调用工具】如果用户这句话是在要求推荐配体、选择配体、选择离子或进入下一步，"
              "调用对应工具，不要只用文字回答；上面“本轮类型”的说明只约束你的文字措辞，不禁止调用工具。"
              "工具成功后用一句话确认即可。")


# 最近一次响应仅对同一服务、模型及凭据生效；不把配置密钥暴露给前端。


class Application:
    """阶段 1 的服务依赖容器；业务方法将在阶段 2 逐个迁移到目标模块。"""

    def __init__(self, settings, catalog=None, config_path=None):
        self.settings = settings
        self.catalog = catalog if catalog is not None else Catalog(settings.data_dir)
        self.config_path = config_path
        self.last_runtime = None
        self.history_limit = HISTORY_LIMIT

    def is_offline(self):
        return self.settings.is_offline()


    def public_config(self):
        return public_config(self.settings, self.config_path)


    def match_ligand(self, query):
        q = (query or "").strip()
        if not q:
            return dict(matched=False, reason="empty")
        m = re.fullmatch(r"[Ll]\s*0*(\d{1,2})", q)              # L19 / l 19 / L019
        if m:
            lid = f"L{int(m.group(1)):02d}"
            hit = next((l for l in self.catalog.ligands if l["id"] == lid), None)
            if hit:
                return dict(matched=True, ligand_id=lid, how="编号")
        hit = next((l for l in self.catalog.ligands if norm_text(l["name"]) == norm_text(q)), None)
        if hit:
            return dict(matched=True, ligand_id=hit["id"], how="名称")
        if Chem is not None:
            mol = Chem.MolFromSmiles(q)
            if mol is None:
                return dict(matched=False, reason="invalid_smiles")
            for a in mol.GetAtoms():
                a.SetAtomMapNum(0)
            key = Chem.MolToInchiKey(mol)
            hit = next((l for l in self.catalog.ligands if l["inchikey"] == key), None)
            if hit:
                return dict(matched=True, ligand_id=hit["id"], how="InChIKey（RDKit 规范化）")
            return dict(matched=False, reason="not_precomputed", canonical=Chem.MolToSmiles(mol), inchikey=key)
        plain = re.sub(r":\d+\]", "]", q)
        hit = next((l for l in self.catalog.ligands if plain in (l["smiles"], l["smiles_source"])), None)
        if hit:
            return dict(matched=True, ligand_id=hit["id"], how="规范 SMILES 字符串")
        return dict(matched=False, reason="not_precomputed")


    def read_prompt(self, name):
        p = self.settings.prompts_dir / name
        return p.read_text(encoding="utf-8") if p.exists() else ""


    def step_prompt(self, step, mode):
        """自动讲解保留“引导”行；用户提问时删掉，避免模型顺手催下一步。"""
        text = self.read_prompt(f"step{step}.md")
        if mode != "narrate":
            text = re.sub(r"(?m)^\s*[-*]?\s*（仅自动讲解时）引导[:：].*$", "", text)
        return text


    def trim_history(self, history):
        """取最近 self.history_limit 条消息，但不能把一组工具调用切成两半。

        ⚠️ 坑：每条 role="tool" 消息都必须紧跟在发出这个 tool_call 的 assistant 消息后面。
        如果截断点正好落在 tool 消息上，DeepSeek 会因为“找不到对应的 tool_call”而返回 400。
        所以截断点往前挪，直到不是 tool 消息为止。
        """
        start = max(0, len(history) - self.history_limit)
        while start > 0 and history[start].get("role") == "tool":
            start -= 1
        return history[start:]


    def runtime_key(self):
        return (self.settings.base_url, self.settings.model, self.settings.api_key, bool(self.settings.mock), bool(self.settings.offline_only))


    def runtime_info(self):
        info = {"requested_model": self.settings.model}
        cached = self.last_runtime
        if cached and cached[0] == self.runtime_key():
            info.update(cached[1])
        return info


    def build_messages(self, step, state, history, mode, with_tools=False):
        system = self.read_prompt("system.md") + "\n\n" + self.step_prompt(step, mode) + "\n\n" + MODE_GUIDE[mode]
        if with_tools:
            system += "\n\n" + TOOL_GUIDE
        # 配体目录：供模型识别编号和名称。推荐时由 search_ligands 工具在程序里按字段筛选，更可靠。
        catalog = [{k: l.get(k) for k in ("id", "name", "kappa", "denticity", "series", "client", "note")} for l in self.catalog.ligands]
        system += "\n配体目录（识别编号与名称用；推荐请调用 search_ligands）：\n" + json.dumps(catalog, ensure_ascii=False)
        facts = "【当前演示状态（由前端提供，数值以此为准，不得改动或编造）】\n" + json.dumps(state, ensure_ascii=False, indent=1)
        facts += "\n\n【运行信息】\n" + json.dumps(self.runtime_info(), ensure_ascii=False)
        msgs = [{"role": "system", "content": system}, {"role": "system", "content": facts}]
        for m in self.trim_history(history):
            api_m = to_api_message(m)
            # 普通的空消息丢掉；但带 tool_calls 的 assistant 消息 content 本来就可能为空，不能丢
            if api_m and (api_m.get("content") or api_m.get("tool_calls") or api_m["role"] == "tool"):
                msgs.append(api_m)
        if mode == "narrate":
            msgs.append({"role": "user", "content": f"请讲解第 {step} 步，并引导进入下一步。"})
        return msgs


    def stream_llm(self, messages, meta, tools=None, tool_choice=None):
        """调用 {base_url}/chat/completions（stream=true），逐段产出正文。出错时抛异常。

        推理型模型（如 deepseek-flash / deepseek-reasoner）的思考过程走 reasoning_content，
        不显示，但同样占 max_tokens；max_tokens 设小了正文会在句中被截断（finish_reason = length）。

        结束后写入 meta：
          finish_reason      结束原因（"stop" / "length" / "tool_calls"）
          tool_calls         模型请求调用的工具（已拼接完整）；没有则为 []
          reasoning_content  思考内容；有 tool_calls 时前端要原样存下，下一轮回传
        """
        url = self.settings.base_url.rstrip("/") + "/chat/completions"
        payload = dict(model=self.settings.model, messages=messages, stream=True,
                       temperature=self.settings.temperature,
                       max_tokens=self.settings.max_tokens)
        if tools:
            payload["tools"] = tools                          # ① 把工具说明书一起发给模型
            if tool_choice:
                payload["tool_choice"] = tool_choice           # "auto"：模型自己决定；"none"：本轮禁止调工具
        req = urllib.request.Request(url, data=json.dumps(payload).encode(), method="POST", headers={
            "Content-Type": "application/json", "Authorization": f"Bearer {self.settings.api_key}"})

        request_key = self.runtime_key()
        response_runtime = {}
        calls = {}            # index -> 正在拼接的 tool_call
        reasoning = []
        text_filter = tool_markup.StreamFilter()   # 兜底：模型把工具调用写进正文时截下来（见 tool_markup.py）
        with urllib.request.urlopen(req, timeout=self.settings.timeout_s) as resp:
            for raw in resp:
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                event = json.loads(data)
                for field in ("model", "system_fingerprint"):
                    if event.get(field) is not None:
                        response_runtime[field] = event[field]
                # 每次响应从空值开始，避免把上一响应的指纹误配到本次模型。
                self.last_runtime = (request_key, dict(response_runtime))
                for ch in event.get("choices") or []:
                    meta["finish_reason"] = ch.get("finish_reason") or meta.get("finish_reason")
                    delta = ch.get("delta") or {}
                    if delta.get("reasoning_content"):
                        reasoning.append(delta["reasoning_content"])
                    if delta.get("content"):
                        yield from text_filter.feed(delta["content"])
                    # ② 模型的“请求单”
                    # ⚠️ 坑：流式模式下，一个 tool_call 会被拆成很多片到达：
                    #   第一片带 id 和 function.name，后面每片只带 arguments 的一小段字符串。
                    #   要按 index 归到同一个 tool_call 里，把 arguments 逐段拼起来，流结束后才是完整 JSON。
                    for tc in delta.get("tool_calls") or []:
                        slot = calls.setdefault(tc.get("index", 0), {
                            "id": "", "type": "function", "function": {"name": "", "arguments": ""}})
                        if tc.get("id"):
                            slot["id"] = tc["id"]
                        fn = tc.get("function") or {}
                        if fn.get("name") and not slot["function"]["name"]:
                            slot["function"]["name"] = fn["name"]
                        if fn.get("arguments"):
                            slot["function"]["arguments"] += fn["arguments"]
        yield from text_filter.finish()
        meta["tool_calls"] = [calls[i] for i in sorted(calls)]
        if text_filter.calls:
            # ⚠️ 坑：DeepSeek V4 偶尔把工具调用写成正文里的 <｜DSML｜…> 标记，而不是 tool_calls 字段。
            # 这里把成功解析的调用补进 tool_calls（与原生调用去重），前端照常执行。
            meta["tool_calls"], added, dropped = tool_markup.merge_tool_calls(meta["tool_calls"], text_filter.calls)
            sys.stderr.write(f"正文中的工具调用标记：转换 {added} 个，与原生 tool_calls 重复而丢弃 {dropped} 个\n")
        if text_filter.rejected:
            sys.stderr.write(f"正文中有 {text_filter.rejected} 段工具调用标记不完整，未执行，已原样显示\n")
        meta["markup_stats"] = {"native":len(calls), "converted":len(text_filter.calls), "rejected":text_filter.rejected}
        meta["reasoning_content"] = "".join(reasoning)


    def llm_reachable(self):
        """GET {base_url}/models 探活（3 秒）；只说明网络与密钥可用，不保证后续调用成功。"""
        req = urllib.request.Request(self.settings.base_url.rstrip("/") + "/models",
                                     headers={"Authorization": f"Bearer {self.settings.api_key}"})
        try:
            with urllib.request.urlopen(req, timeout=3):
                return True
        except (urllib.error.URLError, socket.timeout, TimeoutError, OSError):
            return False


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        self._app = a[2].app  # 每个请求固定一个配置快照，热更新不混用新旧配置。
        super().__init__(*a, directory=str(self._app.settings.web_dir), **kw)

    @property
    def app(self):
        return self._app

    def log_message(self, fmt, *args):            # 只记 API，静态文件不刷屏
        if self.path.startswith("/api/"):
            sys.stderr.write("%s %s\n" % (self.log_date_time_string(), fmt % args))

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def send_json(self, obj, status=HTTPStatus.OK):
        data = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def read_body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > 200_000:
            raise ValueError("请求太大")
        return json.loads(self.rfile.read(n) or b"{}")

    def from_localhost(self):
        return self.client_address[0] in ("127.0.0.1", "::1")

    def do_GET(self):
        if self.path == "/api/status":
            if self.app.settings.mock:
                llm = "mock"
            else:
                llm = "offline" if self.app.is_offline() else ("online" if self.app.llm_reachable() else "unreachable")
            return self.send_json(dict(llm=llm, model=self.app.runtime_info().get("model", self.app.settings.model), requested_model=self.app.settings.model, system_fingerprint=self.app.runtime_info().get("system_fingerprint"), rdkit=Chem is not None))
        if self.path == "/api/config":
            return self.send_json(dict(self.app.public_config(), editable=self.from_localhost()))
        return super().do_GET()

    def do_POST(self):
        try:
            body = self.read_body()
        except (ValueError, json.JSONDecodeError) as e:
            return self.send_json(dict(error=str(e)), HTTPStatus.BAD_REQUEST)
        if self.path == "/api/match":
            return self.send_json(self.app.match_ligand(body.get("query")))
        if self.path == "/api/chat":
            return self.chat(body)
        if self.path in ("/api/config", "/api/config/test"):
            return self.config(body, test=self.path.endswith("/test"))
        self.send_json(dict(error="not found"), HTTPStatus.NOT_FOUND)

    def config(self, body, test):
        """设置只允许本机修改：密钥写进服务进程和 config.json，不回传给浏览器。"""
        if not self.from_localhost():
            return self.send_json(dict(error="只能在运行服务的这台电脑上修改设置"), HTTPStatus.FORBIDDEN)
        with self.server.config_lock:
            current = self.server.app
            try:
                settings = update_settings(current.settings, body)
                candidate = Application(settings, current.catalog, current.config_path)
                if test:  # 临时实例探活，不修改共享状态。
                    ok = bool(settings.api_key) and candidate.llm_reachable()
                    return self.send_json(dict(ok=ok, error=None if ok else "连不上接口，或密钥无效"))
                if bool(body.get("remember", True)) and current.config_path:
                    save_settings(settings, current.config_path)
                if candidate.runtime_key() == current.runtime_key():
                    candidate.last_runtime = current.last_runtime
                self.server.app = candidate
            except (ValueError, OSError) as e:
                return self.send_json(dict(ok=False, error=str(e)), HTTPStatus.BAD_REQUEST)
        return self.send_json(dict(ok=True, **candidate.public_config()))

    def sse(self, obj):
        self.wfile.write(f"data: {json.dumps(obj, ensure_ascii=False)}\n\n".encode())
        self.wfile.flush()

    def chat(self, body):
        step = int(body.get("step") or 1)
        state = body.get("state") or {}
        history = body.get("messages") or []
        mode = answer_mode(history)
        # 工具只在用户提问时提供；自动讲解不需要改界面，不给工具
        tools = body.get("tools") if mode != "narrate" else None
        tool_choice = body.get("tool_choice") if body.get("tool_choice") in ("auto", "none") else "auto"
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.end_headers()
        free_question = mode != "narrate"
        error = None
        if self.app.settings.mock and mode != "narrate":
            llm, source = mock_llm.stream, "mock"            # 模拟模型：规则代替 DeepSeek，接口完全相同
        elif not self.app.is_offline() and not self.app.settings.mock:
            llm, source = self.app.stream_llm, "deepseek"
        else:
            llm, source = None, None                          # 离线；或模拟模式下的自动讲解 → 用预写文本
        if llm:
            if tools:
                sys.stderr.write(f"→ {source}：{len(history)} 条消息，{len(tools)} 个工具，tool_choice={tool_choice}\n")
            try:
                meta = {}
                for delta in llm(self.app.build_messages(step, state, history, mode, bool(tools)), meta, tools, tool_choice):
                    self.sse(dict(delta=delta))
                if meta.get("tool_calls"):
                    # ② 模型请求调用工具：已在 stream_llm 里拼完整，这里一次性发给前端去执行
                    self.sse(dict(tool_calls=meta["tool_calls"],
                                  reasoning_content=meta.get("reasoning_content") or None))
                return self.sse(dict(done=True, source=source, mode=mode, runtime=self.app.runtime_info(),
                                     reasoning_content=meta.get("reasoning_content"),
                                     truncated=meta.get("finish_reason") == "length"))
            except (urllib.error.URLError, socket.timeout, TimeoutError, OSError, KeyError, json.JSONDecodeError) as e:
                error = f"{type(e).__name__}: {e}"[:200]
                sys.stderr.write(f"LLM 调用失败，改用兜底讲解：{error}\n")
        if free_question:
            text = self.app.read_prompt("fallback_question.md") or "当前为离线演示模式，自由提问需要连接 DeepSeek。"
        else:
            text = fill(self.app.read_prompt(f"fallback_step{step}.md"), state)
        for chunk in re.findall(r".{1,12}", text, flags=re.S):   # 分段推送，前端观感与在线一致
            self.sse(dict(delta=chunk))
        self.sse(dict(done=True, source="mock" if self.app.settings.mock else "fallback", mode=mode, error=error))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=str(HERE / "config.json"))
    ap.add_argument("--port", type=int)
    ap.add_argument("--host")
    ap.add_argument("--offline", action="store_true", help="不调用 DeepSeek，只用兜底讲解")
    ap.add_argument("--mock", action="store_true",
                    help="用规则“模拟模型”代替 DeepSeek，不需要密钥也能演示和学习 tool call 全流程")
    a = ap.parse_args()
    try:
        settings = load_settings(a.config, {"host": a.host, "port": a.port,
                                           "offline_only": True if a.offline else None,
                                           "mock": True if a.mock else None})
    except (ValueError, OSError) as error:
        ap.error(str(error))
    app = Application(settings, config_path=Path(a.config).resolve())
    host, port = settings.host, settings.port
    mode = ("模拟模型（--mock）" if app.settings.mock else
            "离线兜底" if app.is_offline() else f"{app.settings.model} @ {app.settings.base_url}")
    print(f"Demo: http://{host}:{port}/   讲解：{mode}   RDKit：{'有' if Chem else '无'}   配体 {len(app.catalog.ligands)} 个")
    try:
        httpd = ThreadingHTTPServer((host, port), Handler)
        httpd.app = app
        httpd.config_lock = RLock()
        httpd.serve_forever()
    except OSError as e:
        if getattr(e, "errno", None) in (48, 98, 10048):
            print(f"端口 {port} 已被占用。请关闭占用该端口的程序，或运行：python server.py --port {port + 1}")
            raise SystemExit(1)
        raise


if __name__ == "__main__":
    main()
