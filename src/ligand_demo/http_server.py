"""由启动入口调用的 HTTP 层与运行时容器；业务由 ChatService 负责。

Demo 后端：静态文件 + SMILES 匹配 + DeepSeek（OpenAI 兼容）讲解代理。只用标准库。

    python -m ligand_demo serve [--config config.json] [--port 8000] [--offline | --mock]
    （兼容写法：python server.py ...）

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

import json
import logging
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from threading import RLock

from ligand_demo.catalog import Catalog
from ligand_demo.chat import ChatService
from ligand_demo.config import public_config, save_settings, update_settings
from ligand_demo.matching import Chem, match_ligand

logger = logging.getLogger(__name__)


class Application:
    """一个服务的运行时容器，统一持有配置、目录和对话服务，更新时整体替换。"""

    def __init__(self, settings, catalog=None, config_path=None):
        self.settings = settings
        self.catalog = catalog if catalog is not None else Catalog(settings.data_dir)
        self.config_path = config_path
        self.chat_service = ChatService(settings, self.catalog)

    def is_offline(self):
        return self.settings.is_offline()

    def public_config(self):
        return public_config(self.settings, self.config_path)

    def runtime_key(self):
        return self.chat_service.probe_client.runtime_key()

    def runtime_info(self):
        return self.chat_service.probe_client.runtime_info()

    def llm_reachable(self):
        return self.chat_service.probe_client.reachable()

    def status(self):
        if self.settings.mock:
            llm = "mock"
        else:
            llm = "offline" if self.is_offline() else ("online" if self.llm_reachable() else "unreachable")
        return dict(
            llm=llm,
            model=self.runtime_info().get("model", self.settings.model),
            requested_model=self.settings.model,
            system_fingerprint=self.runtime_info().get("system_fingerprint"),
            rdkit=Chem is not None,
        )


class Handler(SimpleHTTPRequestHandler):
    server: "DemoHTTPServer"  # 只给类型检查用：本 Handler 只挂在 DemoHTTPServer 上

    def __init__(self, *a, **kw):
        self._app = a[2].app  # 每个请求固定一个配置快照，热更新不混用新旧配置。
        super().__init__(*a, directory=str(self._app.settings.web_dir), **kw)

    @property
    def app(self):
        return self._app

    def log_message(self, fmt, *args):  # 只记 API，静态文件不刷屏
        if self.path.startswith("/api/"):
            logger.info("%s %s", self.log_date_time_string(), fmt % args)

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
            return self.send_json(self.app.status())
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
        try:
            result = self.server.configure(body, test)
        except (ValueError, OSError) as e:
            return self.send_json(dict(ok=False, error=str(e)), HTTPStatus.BAD_REQUEST)
        return self.send_json(result)

    def sse(self, obj):
        self.wfile.write(f"data: {json.dumps(obj, ensure_ascii=False)}\n\n".encode())
        self.wfile.flush()

    def chat(self, body):
        events = self.app.chat_service.events(body)
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.end_headers()
        try:
            for event in events:
                self.sse(event)
        finally:
            events.close()


class DemoHTTPServer(ThreadingHTTPServer):
    """持有运行时依赖和配置更新锁；请求只读取一个固定快照。"""

    def __init__(self, address, app):
        self.app = app
        self.config_lock = RLock()
        super().__init__(address, Handler)

    def configure(self, body, test=False):
        with self.config_lock:
            current = self.app
            settings = update_settings(current.settings, body)
            candidate = Application(settings, current.catalog, current.config_path)
            if test:  # 临时实例探活，不修改共享状态。
                ok = bool(settings.api_key) and candidate.llm_reachable()
                return dict(ok=ok, error=None if ok else "连不上接口，或密钥无效")
            if bool(body.get("remember", True)) and current.config_path:
                save_settings(settings, current.config_path)
            if candidate.runtime_key() == current.runtime_key():
                candidate.chat_service.probe_client.last_runtime = current.chat_service.probe_client.last_runtime
            self.app = candidate
        return dict(ok=True, **candidate.public_config())
