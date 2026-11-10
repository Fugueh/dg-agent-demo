"""入口与启动器回归：不安装依赖，不打开浏览器，不改动预计算数据。

python tests/package-cli.py
"""

import os
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from ligand_demo import launcher


def main():
    env = dict(os.environ, PYTHONPATH=str(ROOT / "src"), PYTHONUTF8="1")
    env.pop("DEEPSEEK_API_KEY", None)
    # 四个子命令都能看帮助；无 RDKit 时 build-data 也能导入
    for command in ("serve", "launch", "check", "build-data"):
        result = subprocess.run(
            [sys.executable, "-m", "ligand_demo", command, "--help"],
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=20,
        )
        assert result.returncode == 0, (command, result.stderr)
    result = subprocess.run(
        [sys.executable, "-c", "import sys; import ligand_demo.build_data; assert 'rdkit' not in sys.modules"],
        env=env,
        capture_output=True,
        timeout=20,
    )
    assert result.returncode == 0

    # 只安装 pyproject 里 rdkit 组的发行包，不安装本项目自身
    with patch.object(launcher.subprocess, "run") as run:
        run.return_value.returncode = 0
        assert launcher.pip_install("project-venv-python") is True
        args = run.call_args.args[0]
        assert args[:4] == ["project-venv-python", "-m", "pip", "install"]
        assert launcher.optional_requirements("rdkit") == [a for a in args if a.startswith("rdkit")]
        assert "-e" not in args and "." not in args and "requirements.txt" not in " ".join(args)

    # 客户已有解释器（--no-venv）：不建环境、不装任何东西
    with patch.object(launcher.subprocess, "run") as run:
        assert launcher.ensure_python(no_venv=True) == sys.executable
        run.assert_not_called()

    # 项目 .venv 里安装失败：仍返回 .venv 解释器并写标记，降级运行
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        (root / "pyproject.toml").write_bytes((ROOT / "pyproject.toml").read_bytes())
        vpy = launcher.venv_python(root / ".venv")
        vpy.parent.mkdir(parents=True)
        vpy.touch()
        with (
            patch.object(launcher, "HERE", root),
            patch.object(launcher, "can_run", return_value=True),
            patch.object(launcher, "can_import", side_effect=lambda py, module: module == "pip"),
            patch.object(launcher, "pip_install", return_value=False) as install,
            patch.dict(os.environ, {"DG_DEMO_NO_VENV": ""}),
        ):
            assert launcher.ensure_python() == str(vpy)
            install.assert_called_once_with(str(vpy))
            assert (root / ".venv" / launcher.READY).exists()

    # launch 转发 --mock/--offline/端口给 serve，并让子进程从 src/ 加载包
    with (
        patch.object(launcher, "ensure_python", return_value=sys.executable),
        patch.object(launcher, "free_port", return_value=18001),
        patch.object(launcher.subprocess, "call", return_value=0) as call,
        patch.object(launcher.threading, "Thread") as thread,
    ):
        assert launcher.main(["--no-venv", "--no-browser", "--mock", "--offline"]) == 0
        args = call.call_args.args[0]
        assert args == [sys.executable, "-m", "ligand_demo", "serve", "--port", "18001", "--offline", "--mock"]
        assert call.call_args.kwargs["env"]["PYTHONPATH"].split(os.pathsep)[0] == str(ROOT / "src")
        thread.assert_not_called()
        assert launcher.main(["--no-venv", "--unknown-is-ignored"]) == 0
        thread.return_value.start.assert_called_once()
    print("PASS: 四个入口、RDKit 延迟加载、仅安装可选依赖、客户环境零安装及失败降级、launch 参数转发")


if __name__ == "__main__":
    main()
