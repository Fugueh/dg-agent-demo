"""由服务器加载预计算目录，供匹配和提示词使用；不执行模型请求或工具。"""

import json
from pathlib import Path
from typing import Any, Optional


class Catalog:
    """一个数据目录对应一个实例，避免多个服务共享可变目录。"""

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir
        self.ligands: list[dict[str, Any]] = json.loads(
            (data_dir / "ligands.json").read_text(encoding="utf-8")
        )

    def find_ligand(self, ligand_id: str) -> Optional[dict[str, Any]]:
        return next((ligand for ligand in self.ligands if ligand["id"] == ligand_id), None)

    def load_metals(self) -> list[dict[str, Any]]:
        # 按需读取，保持服务启动时仅要求配体表的原有行为。
        return json.loads((self.data_dir / "metals.json").read_text(encoding="utf-8"))
