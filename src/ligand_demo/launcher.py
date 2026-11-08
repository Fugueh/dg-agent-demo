"""一键启动器（原根目录 launcher.py）：装环境（可选）→ 选端口 → 起服务 → 自动开浏览器。

由 cli 的 launch 子命令调用；start_demo.bat → start_demo.ps1 会以 --no-venv 调用它：
    python -m ligand_demo launch [--offline] [--mock] [--port 8000] [--no-venv] [--no-browser]
不参与 tool call 流程，只负责把 serve 子命令跑起来。

设计取舍：
- 优先用本目录 .venv（不污染系统 Python）；建不出来或装不上 rdkit 就退回系统 Python。
- rdkit 只是可选依赖（SMILES 规范化匹配），装不上也照常演示。
- 依赖只在 pyproject.toml 声明一份；这里只读取 rdkit 可选依赖组装进 .venv，不安装本项目自身。
  服务进程通过 PYTHONPATH=src 直接加载源码，所以客户已有的解释器（--no-venv）什么都不用装。
- 端口 8000 被占用时自动往后找 8001–8010，不抛 traceback。
"""

import argparse
import ast
import logging
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser

from ligand_demo.config import PROJECT_ROOT as HERE

logger = logging.getLogger(__name__)
MIN_PY = (3, 9)
READY = ".dg_demo_ready"
SRC = HERE / "src"


def optional_requirements(group):
    """读取本项目可选依赖的字符串数组；兼容没有 tomllib 的 Python 3.9/3.10。

    仅识别本项目采用的简单数组写法，不冒充完整 TOML 解析器。
    ⚠️ 坑：若以后改用复杂 TOML 写法，应显式调整这里，不能默默跳过 RDKit 安装。
    """
    text = (HERE / "pyproject.toml").read_text(encoding="utf-8")
    section = re.search(r"(?ms)^\[project\.optional-dependencies\]\s*\n(.*?)(?=^\[|\Z)", text)
    entry = re.search(r"(?ms)^" + re.escape(group) + r"\s*=\s*(\[.*?\])", section.group(1)) if section else None
    if entry is None:
        raise ValueError(f"pyproject.toml 缺少可选依赖组 {group}")
    try:
        requirements = ast.literal_eval(entry.group(1))
    except (SyntaxError, ValueError) as error:
        raise ValueError("可选依赖需要使用字符串数组") from error
    if (
        not isinstance(requirements, list)
        or not requirements
        or not all(isinstance(item, str) and item for item in requirements)
    ):
        raise ValueError("可选依赖需要使用非空字符串数组")
    return requirements


def venv_python(venv):
    return venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def can_run(py):
    try:
        return (
            subprocess.run(
                [py, "-c", "import sys"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20
            ).returncode
            == 0
        )
    except (OSError, subprocess.SubprocessError):
        return False


def can_import(py, mod):
    try:
        return (
            subprocess.run(
                [py, "-c", f"import {mod}"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30
            ).returncode
            == 0
        )
    except (OSError, subprocess.SubprocessError):
        return False


def pip_install(py):
    # 只安装 rdkit 组里的发行包，不安装本项目自身（服务靠 PYTHONPATH 加载源码）。
    try:
        requirements = optional_requirements("rdkit")
    except (OSError, ValueError) as error:
        logger.info(f"读取可选依赖失败：{error}")
        return False
    # 项目依赖统一走 USTC，不回退到其他安装源。
    tries = [
        [
            py,
            "-m",
            "pip",
            "install",
            *requirements,
            "--disable-pip-version-check",
            "-i",
            "https://mirrors.ustc.edu.cn/pypi/simple",
        ]
    ]
    for cmd in tries:
        logger.info("安装依赖（首次启动需要联网，约 1–3 分钟）…")
        try:
            if subprocess.run(cmd, cwd=HERE, timeout=600).returncode == 0:
                return True
        except (OSError, subprocess.SubprocessError):
            pass
    return False


def ensure_python(no_venv=False):
    """返回要用来跑服务的 Python；尽量带 rdkit。"""
    if os.environ.get("DG_DEMO_NO_VENV") or no_venv:
        logger.info(f"使用系统 Python：{sys.executable}")
        return sys.executable

    venv = HERE / ".venv"
    vpy = venv_python(venv)
    if not vpy.exists() or not can_run(str(vpy)):
        if venv.exists():
            shutil.rmtree(venv, ignore_errors=True)  # 清掉上次失败留下的半成品
        logger.info("首次启动：创建本地运行环境 .venv …")
        try:
            subprocess.run([sys.executable, "-m", "venv", str(venv)], cwd=HERE, timeout=180, check=True)
        except (OSError, subprocess.SubprocessError) as e:
            logger.info(f"创建 .venv 失败（{e}），改用系统 Python。")
            shutil.rmtree(venv, ignore_errors=True)
            return sys.executable
    if not vpy.exists() or not can_run(str(vpy)) or not can_import(str(vpy), "pip"):
        logger.info("本地环境不完整（缺 pip），改用系统 Python。")
        shutil.rmtree(venv, ignore_errors=True)
        return sys.executable

    # 标记文件比 pyproject.toml 旧，说明依赖声明改过，需要重新装一次。
    marker = venv / READY
    need = True
    if marker.exists():
        try:
            need = marker.stat().st_mtime < (HERE / "pyproject.toml").stat().st_mtime
        except OSError:
            need = True
    if need:
        ok = pip_install(str(vpy))
        logger.info(
            "依赖安装完成。" if ok else "依赖安装失败：rdkit 不可用，演示仍可运行（只认规范 SMILES / 编号 / 名称）。"
        )
        try:
            marker.write_text(time.strftime("%Y-%m-%d %H:%M:%S"), encoding="utf-8")
        except OSError:
            pass

    if not can_import(str(vpy), "rdkit"):
        logger.info("提示：当前环境没有 rdkit，SMILES 只做字符串/编号/名称匹配。")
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


def source_env():
    """让子进程直接从 src/ 加载本包：.venv 和客户解释器里都没有安装本项目。"""
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(p for p in (str(SRC), env.get("PYTHONPATH")) if p)
    return env


def main(argv=None):
    ap = argparse.ArgumentParser(description="一键启动：选解释器、选端口、起服务并打开浏览器")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--mock", action="store_true")
    ap.add_argument("--no-venv", action="store_true")
    ap.add_argument("--no-browser", action="store_true")
    a, _ = ap.parse_known_args(argv)

    if sys.version_info < MIN_PY:
        logger.info(f"需要 Python {MIN_PY[0]}.{MIN_PY[1]} 及以上，当前是 {sys.version.split()[0]}。")
        return 2

    py = ensure_python(a.no_venv)
    port = free_port(a.port)
    if port is None:
        logger.info(f"端口 {a.port}–{a.port + 10} 都被占用，请关掉占用程序后重试。")
        return 1
    url = f"http://127.0.0.1:{port}/"
    logger.info("")
    logger.info(f"演示地址：{url}")
    logger.info("关闭这个窗口或按 Ctrl+C 即可停止服务。")
    logger.info("")
    if not a.no_browser:
        threading.Thread(target=open_when_ready, args=(port, url), daemon=True).start()

    cmd = [py, "-m", "ligand_demo", "serve", "--port", str(port)]
    if a.offline:
        cmd.append("--offline")
    if a.mock:
        cmd.append("--mock")
    try:
        return subprocess.call(cmd, cwd=HERE, env=source_env())
    except KeyboardInterrupt:
        return 0
