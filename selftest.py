"""环境自检：python selftest.py [--config config.json]

在一个空闲端口上临时启动 server.py，逐项检查后自动关闭，不改任何文件：
  1. Python 版本、RDKit 是否可用
  2. 数据文件齐全（42 个配体、210 个体系、前端库）
  3. 页面与接口：/、/api/status、/api/match、/api/chat（离线兜底）
  4. 配了 api_key 时，再真实调用一次 DeepSeek（不配就跳过）
全部通过返回 0。
"""
import argparse, json, socket, subprocess, sys, time, urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
results = []


def check(name, ok, detail=""):
    results.append(ok)
    print(f"  [{'通过' if ok else '失败'}] {name}{('：' + detail) if detail else ''}")
    return ok


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def get(url, timeout=10):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return r.status, r.read()


def post(url, body, timeout=10):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8")


def sse_text(raw):
    text, done = "", {}
    for line in raw.splitlines():
        if line.startswith("data:"):
            ev = json.loads(line[5:])
            text += ev.get("delta", "")
            if ev.get("done"):
                done = ev
    return text, done
def static_checks():
    print("1. 运行环境")
    v = sys.version_info
    check(f"Python {v.major}.{v.minor}.{v.micro}", v >= (3, 9), "" if v >= (3, 9) else "需要 3.9 及以上")
    try:
        import rdkit
        check(f"RDKit {rdkit.__version__}", True, "SMILES 任意写法都能匹配")
    except ImportError:
        print("  [提示] 未安装 RDKit：只认规范 SMILES、编号（L19）和名称。可选：pip install -r requirements.txt")

    print("2. 数据文件")
    data = HERE / "web" / "data"
    try:
        n_lig = len(json.loads((data / "ligands.json").read_text(encoding="utf-8")))
        check("配体表", n_lig == 42, f"{n_lig} 个")
    except (OSError, ValueError) as e:
        check("配体表", False, str(e))
    n_sys = len(list((data / "systems").glob("*.json"))) if (data / "systems").exists() else 0
    check("体系数据", n_sys == 210, f"{n_sys} 个")
    for f in ("metals.json", "water.json"):
        check(f, (data / f).exists())
    for f in ("3Dmol-min-2.5.5.js", "smiles-drawer-2.1.7.min.js"):
        check(f"前端库 {f}", (HERE / "web" / "vendor" / f).exists())
    for f in ("system.md", "fallback_step1.md", "fallback_step6.md"):
        check(f"提示词 {f}", (HERE / "prompts" / f).exists())
    for f in ("tool-schemas.js", "model-client.js", "tool-executor.js", "agent-loop.js"):
        check(f"工具调用 agent/{f}", (HERE / "web" / "agent" / f).exists())
    check("模拟模型 mock_llm.py", (HERE / "src" / "ligand_demo" / "llm" / "mock.py").exists())
    check("工具调用兜底 tool_markup.py", (HERE / "src" / "ligand_demo" / "llm" / "dsml.py").exists())


def server_checks(config):
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    args = [sys.executable, "-X", "utf8", str(HERE / "server.py"), "--port", str(port), "--config", str(config)]
    proc = subprocess.Popen(args, cwd=HERE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        print(f"3. 页面与接口（临时端口 {port}）")
        for _ in range(50):
            try:
                get(base + "/api/status", timeout=1)
                break
            except OSError:
                time.sleep(0.2)
        status, page = get(base + "/")
        check("首页", status == 200 and "配体取代" in page.decode("utf-8"))
        st = json.loads(get(base + "/api/status")[1])
        check("状态接口", "llm" in st, f"讲解模式 = {st.get('llm')}，模型 = {st.get('model')}")
        m = json.loads(post(base + "/api/match", {"query": "CN(C)C(=O)N(C)C"}))
        check("SMILES 匹配（L19）", m.get("ligand_id") == "L19", m.get("how", m.get("reason", "")))
        m = json.loads(post(base + "/api/match", {"query": "c1ccccc1"}))
        check("未预置体系提示（苯）", not m.get("matched"))
        status, _ = get(base + "/data/systems/Eu_L19.json")
        check("体系数据可下载", status == 200)
        text, done = sse_text(post(base + "/api/chat", {"step": 2, "state": {"metal": {"label": "Eu³⁺", "charge": 3}}}, timeout=90))
        if st.get("llm") == "online":
            print("4. DeepSeek")
            ok = done.get("source") == "deepseek" and len(text) > 20
            check("真实调用", ok, f"{len(text)} 字" + ("，被截断" if done.get("truncated") else "") if ok else (done.get("error") or "返回为空"))
        else:
            check("离线讲解", done.get("source") == "fallback" and "Eu" in text, f"{len(text)} 字")
            if st.get("llm") == "unreachable":
                check("DeepSeek 连接", False, "已配 api_key 但连不上：检查网络、base_url 和 key")
            else:
                print("4. DeepSeek：未配置 api_key，跳过（页面右上角「设置」里填写）")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=str(HERE / "config.json"))
    a = ap.parse_args()
    print(f"Demo 自检：{HERE}")
    static_checks()
    server_checks(a.config)
    bad = results.count(False)
    print("\n全部通过，可以运行：python server.py" if not bad else f"\n{bad} 项失败，见上方说明。")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
