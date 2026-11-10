"""统一启动入口：配置日志并分派子命令。

子命令：serve（默认，起 HTTP 服务）、check（环境自检）、build-data（重建 web/data，需 RDKit）、
launch（一键启动：选端口、起 serve、开浏览器；start_demo.bat 经 start_demo.ps1 调用它）。
由 python -m ligand_demo（__main__.py）和安装后的 ligand-demo 命令调用。
"""

import argparse
import logging
import sys
from pathlib import Path

from ligand_demo.config import PROJECT_ROOT as HERE
from ligand_demo.config import load_settings


def main(argv=None):
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    args = list(sys.argv[1:] if argv is None else argv)
    command = args.pop(0) if args and args[0] in ("serve", "check", "build-data", "launch") else "serve"
    if command == "check":
        from ligand_demo.selfcheck import main as check

        return check(args)
    if command == "build-data":
        from ligand_demo.build_data import main as build

        return build(args)
    if command == "launch":
        from ligand_demo.launcher import main as launch

        return launch(args)
    return serve(args)


def serve(argv=None):
    from ligand_demo.http_server import Application, DemoHTTPServer
    from ligand_demo.matching import Chem

    ap = argparse.ArgumentParser(
        description="配体演示服务（默认命令 serve）", epilog="其他子命令：check、build-data、launch"
    )
    ap.add_argument("--config", default=str(HERE / "config.json"))
    ap.add_argument("--port", type=int)
    ap.add_argument("--host")
    ap.add_argument("--offline", action="store_true", help="不调用 DeepSeek，只用兜底讲解")
    ap.add_argument(
        "--mock", action="store_true", help="用规则“模拟模型”代替 DeepSeek，不需要密钥也能演示和学习 tool call 全流程"
    )
    a = ap.parse_args(argv)
    try:
        settings = load_settings(
            a.config,
            {
                "host": a.host,
                "port": a.port,
                "offline_only": True if a.offline else None,
                "mock": True if a.mock else None,
            },
        )
    except (ValueError, OSError) as error:
        ap.error(str(error))
    app = Application(settings, config_path=Path(a.config).resolve())
    host, port = settings.host, settings.port
    mode = (
        "模拟模型（--mock）"
        if app.settings.mock
        else "离线兜底"
        if app.is_offline()
        else f"{app.settings.model} @ {app.settings.base_url}"
    )
    logging.info(
        f"Demo: http://{host}:{port}/   讲解：{mode}   RDKit：{'有' if Chem else '无'}   配体 {len(app.catalog.ligands)} 个"
    )
    try:
        httpd = DemoHTTPServer((host, port), app)
        httpd.serve_forever()
    except OSError as e:
        if getattr(e, "errno", None) in (48, 98, 10048):
            logging.error(
                f"端口 {port} 已被占用。请关闭占用该端口的程序，或运行：python -m ligand_demo --port {port + 1}"
            )
            raise SystemExit(1)
        raise
