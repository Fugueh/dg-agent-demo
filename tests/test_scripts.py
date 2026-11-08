"""pytest 入口：把 tests/ 下现有的 Python 测试脚本逐个放进子进程运行。

为什么不直接让 pytest 收集那些脚本：
- 文件名带连字符（tool-call-server.py），不能被 import；
- 有的脚本在模块顶层就执行断言（tool-markup.py），有的会起临时服务，放进同一进程会互相影响。
所以这里只做“运行脚本、检查退出码”，脚本里的断言一行不改，也仍可以 python tests/xxx.py 单独运行。

live-deepseek-smoke.py 会真实调用 DeepSeek 并消耗额度，默认跳过；
需要时设置环境变量 LIGAND_DEMO_LIVE=1 再运行 pytest。
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SCRIPTS = [
    "chat-service.py",
    "model-stream.py",
    "package-cli.py",
    "package-config.py",
    "tool-call-server.py",
    "tool-markup.py",
]
LIVE = "live-deepseek-smoke.py"


def run_script(name):
    env = dict(os.environ, PYTHONUTF8="1")
    env["PYTHONPATH"] = os.pathsep.join(p for p in (str(ROOT / "src"), env.get("PYTHONPATH")) if p)
    result = subprocess.run(
        [sys.executable, str(HERE / name)],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
    )
    assert result.returncode == 0, f"{name} 失败（退出码 {result.returncode}）\n{result.stdout}\n{result.stderr}"
    return result.stdout


@pytest.mark.parametrize("name", SCRIPTS)
def test_script(name):
    output = run_script(name)
    assert "PASS" in output, output


@pytest.mark.skipif(
    os.environ.get("LIGAND_DEMO_LIVE") != "1", reason="真实调用 DeepSeek，设置 LIGAND_DEMO_LIVE=1 才运行"
)
def test_live_deepseek_smoke():
    run_script(LIVE)


def test_all_scripts_registered():
    """新增测试脚本时提醒把它登记到上面的列表里，避免被 pytest 漏掉。"""
    found = {p.name for p in HERE.glob("*.py") if p.name != Path(__file__).name}
    assert found == set(SCRIPTS) | {LIVE}, found ^ (set(SCRIPTS) | {LIVE})
