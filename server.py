"""Demo 后端：静态文件 + SMILES 匹配 + DeepSeek（OpenAI 兼容）讲解代理。只用标准库。

    python server.py [--config config.json] [--port 8000] [--offline]

接口：
  GET  /                     web/ 下的静态文件
  POST /api/match            {"query": "<SMILES / L19 / 名称>"} -> {"matched": bool, "ligand_id", "how", ...}
  POST /api/chat             {"step": 1..7, "state": {...}, "messages": [...]} -> text/event-stream
                             事件：{"delta": "..."}、{"done": true, "source": "deepseek|fallback", "error"?}
  GET  /api/status           {"llm": "online|offline", "model", "rdkit": bool}

api_key 只留在后端。默认只监听 127.0.0.1，没有鉴权：这是演示用服务，不要暴露到公网。
"""
import argparse, json, re, socket, sys, urllib.error, urllib.request
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
WEB = HERE / "web"
PROMPTS = HERE / "prompts"

try:                                          # 有 RDKit（如 chem_env）就做真正的规范化比较
    from rdkit import Chem, RDLogger
    RDLogger.DisableLog("rdApp.*")
except ImportError:
    Chem = None

CONFIG = {}
LIGANDS = []


CONFIG_PATH = None                             # 页面上保存设置时写回这个文件
EDITABLE = ("base_url", "model", "api_key", "offline_only")


def load_config(path, offline):
    cfg = json.loads((HERE / "config.example.json").read_text(encoding="utf-8"))
    cfg.pop("_comment", None)
    if path and Path(path).exists():
        cfg.update(json.loads(Path(path).read_text(encoding="utf-8")))
    cfg["offline_only"] = bool(offline or cfg.get("offline_only"))
    return cfg


def is_offline():
    return bool(CONFIG.get("offline_only") or not CONFIG.get("api_key"))


def mask(key):
    return "" if not key else (key[:3] + "…" + key[-4:] if len(key) > 10 else "已设置")


def public_config():
    """给前端看的配置：密钥只给掩码。"""
    return dict(base_url=CONFIG["base_url"], model=CONFIG["model"], offline_only=bool(CONFIG.get("offline_only")),
                has_key=bool(CONFIG.get("api_key")), key_masked=mask(CONFIG.get("api_key")),
                config_file=str(CONFIG_PATH) if CONFIG_PATH else None)


def update_config(body, persist):
    """页面提交的设置：api_key 为 None/缺省表示不改，空串表示清除。"""
    for k in ("base_url", "model"):
        v = str(body.get(k) or "").strip()
        if v:
            if k == "base_url" and not re.match(r"^https?://", v):
                raise ValueError("接口地址需以 http:// 或 https:// 开头")
            CONFIG[k] = v
    if "api_key" in body and body["api_key"] is not None:
        CONFIG["api_key"] = str(body["api_key"]).strip()
    if "offline_only" in body:
        CONFIG["offline_only"] = bool(body["offline_only"])
    if persist and CONFIG_PATH:
        saved = {}
        if CONFIG_PATH.exists():
            saved = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        saved.update({k: CONFIG[k] for k in EDITABLE})
        CONFIG_PATH.write_text(json.dumps(saved, ensure_ascii=False, indent=2), encoding="utf-8")


def norm_text(s):
    return re.sub(r"[\s\-_,()（）]", "", s).lower()


def match_ligand(query):
    q = (query or "").strip()
    if not q:
        return dict(matched=False, reason="empty")
    m = re.fullmatch(r"[Ll]\s*0*(\d{1,2})", q)              # L19 / l 19 / L019
    if m:
        lid = f"L{int(m.group(1)):02d}"
        hit = next((l for l in LIGANDS if l["id"] == lid), None)
        if hit:
            return dict(matched=True, ligand_id=lid, how="编号")
    hit = next((l for l in LIGANDS if norm_text(l["name"]) == norm_text(q)), None)
    if hit:
        return dict(matched=True, ligand_id=hit["id"], how="名称")
    if Chem is not None:
        mol = Chem.MolFromSmiles(q)
        if mol is None:
            return dict(matched=False, reason="invalid_smiles")
        for a in mol.GetAtoms():
            a.SetAtomMapNum(0)
        key = Chem.MolToInchiKey(mol)
        hit = next((l for l in LIGANDS if l["inchikey"] == key), None)
        if hit:
            return dict(matched=True, ligand_id=hit["id"], how="InChIKey（RDKit 规范化）")
        return dict(matched=False, reason="not_precomputed", canonical=Chem.MolToSmiles(mol), inchikey=key)
    plain = re.sub(r":\d+\]", "]", q)
    hit = next((l for l in LIGANDS if plain in (l["smiles"], l["smiles_source"])), None)
    if hit:
        return dict(matched=True, ligand_id=hit["id"], how="规范 SMILES 字符串")
    return dict(matched=False, reason="not_precomputed")
def read_prompt(name):
    p = PROMPTS / name
    return p.read_text(encoding="utf-8") if p.exists() else ""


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
    if not history or history[-1].get("role") != "user":
        return "narrate"
    return "operate" if OP_WORDS.search(str(history[-1].get("content") or "")) else "explain"


def step_prompt(step, mode):
    """自动讲解保留“引导”行；用户提问时删掉，避免模型顺手催下一步。"""
    text = read_prompt(f"step{step}.md")
    if mode != "narrate":
        text = re.sub(r"(?m)^\s*[-*]?\s*（仅自动讲解时）引导[:：].*$", "", text)
    return text


def build_messages(step, state, history, mode):
    system = read_prompt("system.md") + "\n\n" + step_prompt(step, mode) + "\n\n" + MODE_GUIDE[mode]
    catalog = [{k: l.get(k) for k in ("id", "name", "kappa", "denticity", "note", "metadata")} for l in LIGANDS]
    system += "\n推荐仅限以下目录，给3至4个并解释配位依据；不足则如实说明，不编造性能排名：\n" + json.dumps(catalog, ensure_ascii=False)
    facts = "【当前演示状态（由前端提供，数值以此为准，不得改动或编造）】\n" + json.dumps(state, ensure_ascii=False, indent=1)
    msgs = [{"role": "system", "content": system}, {"role": "system", "content": facts}]
    for m in history[-12:]:                                 # 只带最近几轮，控制长度
        if m.get("role") in ("user", "assistant") and m.get("content"):
            msgs.append({"role": m["role"], "content": str(m["content"])[:4000]})
    if mode == "narrate":
        msgs.append({"role": "user", "content": f"请讲解第 {step} 步，并引导进入下一步。"})
    return msgs


def stream_llm(messages, meta):
    """调用 {base_url}/chat/completions（stream=true），逐段产出正文。出错时抛异常。

    推理型模型（如 deepseek-flash / deepseek-reasoner）的思考过程走 reasoning_content，
    不显示，但同样占 max_tokens；max_tokens 设小了正文会在句中被截断（finish_reason = length）。
    结束原因写进 meta["finish_reason"]。
    """
    url = CONFIG["base_url"].rstrip("/") + "/chat/completions"
    body = json.dumps(dict(model=CONFIG["model"], messages=messages, stream=True,
                           temperature=CONFIG.get("temperature", 0.3),
                           max_tokens=CONFIG.get("max_tokens", 4000))).encode()
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "Content-Type": "application/json", "Authorization": f"Bearer {CONFIG['api_key']}"})
    with urllib.request.urlopen(req, timeout=CONFIG.get("timeout_s", 60)) as resp:
        for raw in resp:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                return
            for ch in json.loads(data).get("choices") or []:
                meta["finish_reason"] = ch.get("finish_reason") or meta.get("finish_reason")
                delta = (ch.get("delta") or {}).get("content")
                if delta:
                    yield delta


def llm_reachable():
    """GET {base_url}/models 探活（3 秒）；只说明网络与密钥可用，不保证后续调用成功。"""
    req = urllib.request.Request(CONFIG["base_url"].rstrip("/") + "/models",
                                 headers={"Authorization": f"Bearer {CONFIG['api_key']}"})
    try:
        with urllib.request.urlopen(req, timeout=3):
            return True
    except (urllib.error.URLError, socket.timeout, TimeoutError, OSError):
        return False


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=str(WEB), **kw)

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
            llm = "offline" if is_offline() else ("online" if llm_reachable() else "unreachable")
            return self.send_json(dict(llm=llm, model=CONFIG["model"], rdkit=Chem is not None))
        if self.path == "/api/config":
            return self.send_json(dict(public_config(), editable=self.from_localhost()))
        return super().do_GET()

    def do_POST(self):
        try:
            body = self.read_body()
        except (ValueError, json.JSONDecodeError) as e:
            return self.send_json(dict(error=str(e)), HTTPStatus.BAD_REQUEST)
        if self.path == "/api/match":
            return self.send_json(match_ligand(body.get("query")))
        if self.path == "/api/chat":
            return self.chat(body)
        if self.path in ("/api/config", "/api/config/test"):
            return self.config(body, test=self.path.endswith("/test"))
        self.send_json(dict(error="not found"), HTTPStatus.NOT_FOUND)

    def config(self, body, test):
        """设置只允许本机修改：密钥写进服务进程和 config.json，不回传给浏览器。"""
        if not self.from_localhost():
            return self.send_json(dict(error="只能在运行服务的这台电脑上修改设置"), HTTPStatus.FORBIDDEN)
        before = dict(CONFIG)
        try:
            update_config(body, persist=not test and bool(body.get("remember", True)))
        except (ValueError, OSError) as e:
            CONFIG.clear(); CONFIG.update(before)
            return self.send_json(dict(ok=False, error=str(e)), HTTPStatus.BAD_REQUEST)
        if test:                                  # 测试：用提交的设置探活一次，然后恢复原设置
            ok = bool(CONFIG.get("api_key")) and llm_reachable()
            CONFIG.clear(); CONFIG.update(before)
            return self.send_json(dict(ok=ok, error=None if ok else "连不上接口，或密钥无效"))
        return self.send_json(dict(ok=True, **public_config()))

    def sse(self, obj):
        self.wfile.write(f"data: {json.dumps(obj, ensure_ascii=False)}\n\n".encode())
        self.wfile.flush()

    def chat(self, body):
        step = int(body.get("step") or 1)
        state = body.get("state") or {}
        history = body.get("messages") or []
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.end_headers()
        mode = answer_mode(history)
        free_question = mode != "narrate"
        error = None
        if not is_offline():
            try:
                meta = {}
                for delta in stream_llm(build_messages(step, state, history, mode), meta):
                    self.sse(dict(delta=delta))
                return self.sse(dict(done=True, source="deepseek", mode=mode,
                                     truncated=meta.get("finish_reason") == "length"))
            except (urllib.error.URLError, socket.timeout, TimeoutError, OSError, KeyError, json.JSONDecodeError) as e:
                error = f"{type(e).__name__}: {e}"[:200]
                sys.stderr.write(f"LLM 调用失败，改用兜底讲解：{error}\n")
        if free_question:
            text = read_prompt("fallback_question.md") or "当前为离线演示模式，自由提问需要连接 DeepSeek。"
        else:
            text = fill(read_prompt(f"fallback_step{step}.md"), state)
        for chunk in re.findall(r".{1,12}", text, flags=re.S):   # 分段推送，前端观感与在线一致
            self.sse(dict(delta=chunk))
        self.sse(dict(done=True, source="fallback", mode=mode, error=error))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=str(HERE / "config.json"))
    ap.add_argument("--port", type=int)
    ap.add_argument("--host")
    ap.add_argument("--offline", action="store_true", help="不调用 DeepSeek，只用兜底讲解")
    a = ap.parse_args()
    global CONFIG_PATH
    CONFIG_PATH = Path(a.config).resolve()
    CONFIG.update(load_config(a.config, a.offline))
    LIGANDS.extend(json.loads((WEB / "data" / "ligands.json").read_text(encoding="utf-8")))
    host, port = a.host or CONFIG.get("host", "127.0.0.1"), a.port or CONFIG.get("port", 8000)
    mode = "离线兜底" if is_offline() else f"{CONFIG['model']} @ {CONFIG['base_url']}"
    print(f"Demo: http://{host}:{port}/   讲解：{mode}   RDKit：{'有' if Chem else '无'}   配体 {len(LIGANDS)} 个")
    try:
        ThreadingHTTPServer((host, port), Handler).serve_forever()
    except OSError as e:
        if getattr(e, "errno", None) in (48, 98, 10048):
            print(f"端口 {port} 已被占用。请关闭占用该端口的程序，或运行：python server.py --port {port + 1}")
            raise SystemExit(1)
        raise


if __name__ == "__main__":
    main()
