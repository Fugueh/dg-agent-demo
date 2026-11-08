"""仅为兼容 python server.py 保留；直接加载本地源码，不安装项目。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))
from ligand_demo.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
