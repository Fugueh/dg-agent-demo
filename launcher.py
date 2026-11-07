"""一键启动器：装环境（可选）→ 选端口 → 起 server.py → 自动开浏览器。

由「启动演示.bat」调用；也可以直接：python launcher.py [--offline] [--port 8000] [--no-venv] [--no-browser]

设计取舍：
- 优先用本目录 .venv（不污染系统 Python）；建不出来或装不上 rdkit 就退回系统 Python。
- rdkit 只是可选依赖（SMILES 规范化匹配），装不上也照常演示。
- 端口 8000 被占用时自动往后找 8001–8010，不抛 traceback。
"""
import argparse
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

APP = Path(__file__).resolve().parent
MIN_PY = (3, 9)
READY = ".dg_demo_ready"


def say(msg):
    print(msg, flush=True)


def venv_python(venv):
    return venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def can_run(py):
    try:
        return subprocess.run([py, "-c", "import sys"], stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=20).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def can_import(py, mod):
    try:
        return subprocess.run([py, "-c", f"import {mod}"], stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=30).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def pip_install(py):
    req = APP / "requirements.txt"
    if not req.exists():
        return True
    # 项目依赖统一走 USTC，不回退到其他安装源。
    tries = [[py, "-m", "pip", "install", "-r", str(req), "--disable-pip-version-check",
              "-i", "https://mirrors.ustc.edu.cn/pypi/simple"]]
    for cmd in tries:
        say("安装依赖（首次启动需要联网，约 1–3 分钟）…")
        try:
            if subprocess.run(cmd, cwd=APP, timeout=600).returncode == 0:
                return True
        except (OSError, subprocess.SubprocessError):
            pass
    return False


def ensure_python():
    """返回要用来跑 server.py 的 Python；尽量带 rdkit。"""
    if os.environ.get("DG_DEMO_NO_VENV") or "--no-venv" in sys.argv:
        say(f"使用系统 Python：{sys.executable}")
        return sys.executable

    venv = APP / ".venv"
    vpy = venv_python(venv)
    if not vpy.exists() or not can_run(str(vpy)):
        if venv.exists():
            shutil.rmtree(venv, ignore_errors=True)          # 清掉上次失败留下的半成品
        say("首次启动：创建本地运行环境 .venv …")
        try:
            subprocess.run([sys.executable, "-m", "venv", str(venv)], cwd=APP, timeout=180, check=True)
        except (OSError, subprocess.SubprocessError) as e:
            say(f"创建 .venv 失败（{e}），改用系统 Python。")
            shutil.rmtree(venv, ignore_errors=True)
            return sys.executable
    if not vpy.exists() or not can_run(str(vpy)) or not can_import(str(vpy), "pip"):
        say("本地环境不完整（缺 pip），改用系统 Python。")
        shutil.rmtree(venv, ignore_errors=True)
        return sys.executable

    marker = venv / READY
    need = True
    if marker.exists():
        try:
            need = marker.stat().st_mtime < (APP / "requirements.txt").stat().st_mtime
        except OSError:
            need = True
    if need:
        ok = pip_install(str(vpy))
        say("依赖安装完成。" if ok else "依赖安装失败：rdkit 不可用，演示仍可运行（只认规范 SMILES / 编号 / 名称）。")
        try:
            marker.write_text(time.strftime("%Y-%m-%d %H:%M:%S"), encoding="utf-8")
        except OSError:
            pass

    if not can_import(str(vpy), "rdkit"):
        say("提示：当前环境没有 rdkit，SMILES 只做字符串/编号/名称匹配。")
    return str(vpy)


def free_port(start):
    """从指定端口往后找 10 个，避免“指定端口不在 8000–8010”时直接失败。"""
    end = start + 10
    for port in range(start, end + 1):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    return None


def open_when_ready(port, url):
    for _ in range(100):
        try:
            with urllib.request.urlopen(url + "api/status", timeout=1):
                break
        except Exception:
            time.sleep(0.2)
    try:
        webbrowser.open(url)
    except Exception:
        pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--mock", action="store_true")
    ap.add_argument("--no-venv", action="store_true")
    ap.add_argument("--no-browser", action="store_true")
    a, _ = ap.parse_known_args()

    if sys.version_info < MIN_PY:
        say(f"需要 Python {MIN_PY[0]}.{MIN_PY[1]} 及以上，当前是 {sys.version.split()[0]}。")
        return 2

    py = ensure_python()
    port = free_port(a.port)
    if port is None:
        say(f"端口 {a.port}–{a.port + 10} 都被占用，请关掉占用程序后重试。")
        return 1
    url = f"http://127.0.0.1:{port}/"
    say("")
    say(f"演示地址：{url}")
    say("关闭这个窗口或按 Ctrl+C 即可停止服务。")
    say("")
    if not a.no_browser:
        threading.Thread(target=open_when_ready, args=(port, url), daemon=True).start()

    cmd = [py, "server.py", "--port", str(port)]
    if a.offline:
        cmd.append("--offline")
    if a.mock:
        cmd.append("--mock")
    try:
        return subprocess.call(cmd, cwd=APP)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
