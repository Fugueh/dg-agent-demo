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

from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "src"))
from ligand_demo.config import Settings, load_settings, public_config, update_settings, save_settings
from ligand_demo.catalog import Catalog
from ligand_demo.llm.mock import MockClient
from ligand_demo.llm.deepseek import DeepSeekClient
from threading import RLock

from ligand_demo.matching import Chem, match_ligand
from ligand_demo.prompts import answer_mode, build_messages, read_prompt, fill


# 操作求助的关键词：命中才允许给“请点击……”。其余提问按技术解释处理。


# 最近一次响应仅对同一服务、模型及凭据生效；不把配置密钥暴露给前端。


class Application:
    """阶段 1 的服务依赖容器；业务方法将在阶段 2 逐个迁移到目标模块。"""

    def __init__(self, settings, catalog=None, config_path=None):
        self.settings = settings
        self.catalog = catalog if catalog is not None else Catalog(settings.data_dir)
        self.config_path = config_path
        self.deepseek_client = DeepSeekClient(settings)
        self.mock_client = MockClient(settings)

    def is_offline(self):
        return self.settings.is_offline()


    def public_config(self):
        return public_config(self.settings, self.config_path)


    def runtime_key(self):
        return self.deepseek_client.runtime_key()

    def runtime_info(self):
        return self.deepseek_client.runtime_info()

    def llm_reachable(self):
        return self.deepseek_client.reachable()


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
            return self.send_json(match_ligand(body.get("query"), self.app.catalog))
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
                    candidate.deepseek_client.last_runtime = current.deepseek_client.last_runtime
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
            llm, source = self.app.mock_client.stream, "mock"            # 模拟模型：规则代替 DeepSeek，接口完全相同
        elif not self.app.is_offline() and not self.app.settings.mock:
            llm, source = self.app.deepseek_client.stream, "deepseek"
        else:
            llm, source = None, None                          # 离线；或模拟模式下的自动讲解 → 用预写文本
        if llm:
            if tools:
                sys.stderr.write(f"→ {source}：{len(history)} 条消息，{len(tools)} 个工具，tool_choice={tool_choice}\n")
            try:
                messages = build_messages(step, state, history, mode, self.app.catalog, self.app.settings.prompts_dir, self.app.runtime_info(), bool(tools))
                with llm(messages, tools, tool_choice) as stream:
                    for delta in stream:
                        self.sse(dict(delta=delta))
                    result = stream.result
                if result.tool_calls:
                    # ② 模型请求调用工具：已在客户端流里拼完整，这里一次性发给前端去执行
                    self.sse(dict(tool_calls=result.tool_calls,
                                  reasoning_content=result.reasoning_content or None))
                return self.sse(dict(done=True, source=source, mode=mode, runtime=self.app.runtime_info(),
                                     reasoning_content=result.reasoning_content,
                                     truncated=result.finish_reason == "length"))
            except (urllib.error.URLError, socket.timeout, TimeoutError, OSError, KeyError, json.JSONDecodeError) as e:
                error = f"{type(e).__name__}: {e}"[:200]
                sys.stderr.write(f"LLM 调用失败，改用兜底讲解：{error}\n")
        if free_question:
            text = read_prompt("fallback_question.md", self.app.settings.prompts_dir) or "当前为离线演示模式，自由提问需要连接 DeepSeek。"
        else:
            text = fill(read_prompt(f"fallback_step{step}.md", self.app.settings.prompts_dir), state)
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
