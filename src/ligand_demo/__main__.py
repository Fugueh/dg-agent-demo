"""python -m ligand_demo 的包入口，统一交给 CLI 分派。"""

from ligand_demo.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
