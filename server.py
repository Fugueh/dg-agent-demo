"""兼容 python server.py 的入口；阶段 3 将参数解析迁入 ligand_demo.cli。

仅通过本地 src 路径加载包，不向用户解释器安装本项目。
"""
import argparse
import logging
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "src"))
from ligand_demo.config import load_settings
from ligand_demo.http_server import Application, DemoHTTPServer
from ligand_demo.matching import Chem


def main():
    logging.basicConfig(level=logging.INFO, format="%(message)s")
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
    logging.info(f"Demo: http://{host}:{port}/   讲解：{mode}   RDKit：{'有' if Chem else '无'}   配体 {len(app.catalog.ligands)} 个")
    try:
        httpd = DemoHTTPServer((host, port), app)
        httpd.serve_forever()
    except OSError as e:
        if getattr(e, "errno", None) in (48, 98, 10048):
            logging.error(f"端口 {port} 已被占用。请关闭占用该端口的程序，或运行：python server.py --port {port + 1}")
            raise SystemExit(1)
        raise


if __name__ == "__main__":
    main()
