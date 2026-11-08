"""阶段 1 配置回归：覆盖顺序、密钥脱敏、写回、实例隔离；不调用外部 API。"""

import json
import os
import sys
import tempfile
import threading
import urllib.request
from http.server import ThreadingHTTPServer
from threading import RLock
from dataclasses import FrozenInstanceError, replace
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from ligand_demo.http_server import Application, DemoHTTPServer
from ligand_demo.config import Settings, load_settings
from ligand_demo.config import public_config, save_settings, update_settings


def main():
    environment = {key: value for key, value in os.environ.items() if key != "DEEPSEEK_API_KEY"}
    with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, environment, clear=True):
        path = Path(directory) / "config.json"
        path.write_text(json.dumps({"model": "file-model", "port": 8123,
                                    "api_key": "file-secret", "custom": "keep"}))
        settings = load_settings(path)
        assert settings.model == "file-model" and settings.port == 8123
        assert load_settings(None).model == "deepseek-flash"
        with patch.dict(os.environ, {"DEEPSEEK_API_KEY": "environment-secret"}):
            assert load_settings(path).api_key == "environment-secret"
            overridden = load_settings(path, {"api_key": "cli-secret", "port": 9001})
            assert overridden.api_key == "cli-secret" and overridden.port == 9001
            assert load_settings(path, {"port": None}).port == 8123
        assert settings.api_key not in repr(settings)
        assert settings.api_key not in json.dumps(public_config(settings, path))
        try:
            settings.port = 9002
        except FrozenInstanceError:
            pass
        else:
            raise AssertionError("Settings 必须不可变")
        for changes in ({"port": 0}, {"port": 65536}, {"port": True},
                        {"temperature": 3}, {"timeout_s": 0}, {"max_tokens": -1},
                        {"base_url": "ftp://host"}, {"base_url": "https://"}):
            try:
                replace(settings, **changes).validate()
            except ValueError:
                pass
            else:
                raise AssertionError(changes)
        assert update_settings(settings, {"api_key": None}).api_key == settings.api_key
        assert update_settings(settings, {}).api_key == settings.api_key
        updated = update_settings(settings, {"api_key": "", "model": "updated"})
        save_settings(updated, path)
        saved = json.loads(path.read_text())
        assert saved["custom"] == "keep" and saved["port"] == 8123
        assert saved["api_key"] == "" and saved["model"] == "updated"
        first, second = Application(settings), Application(updated)
        first.chat_service.probe_client.last_runtime = (first.runtime_key(), {"model": "returned"})
        assert second.runtime_info() == {"requested_model": "updated"}
        assert len(first.catalog.ligands) == 42
        assert first.catalog.find_ligand("L19")["id"] == "L19"
        assert len(first.catalog.load_metals()) == 5
        assert Settings(offline_only=True, mock=True).is_offline() is False
        httpd = DemoHTTPServer(("127.0.0.1", 0), Application(settings, config_path=path))
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        def post(endpoint, body):
            request = urllib.request.Request(
                f"http://127.0.0.1:{httpd.server_port}" + endpoint,
                data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(request, timeout=3) as response:
                return json.load(response)
        try:
            original = httpd.app
            original_file = path.read_bytes()
            def reachable(candidate):
                assert candidate is not original and candidate.settings.model == "probe-model"
                assert httpd.app is original
                return True
            with patch.object(Application, "llm_reachable", reachable):
                assert post("/api/config/test", {"model": "probe-model"})["ok"] is True
            assert httpd.app is original and path.read_bytes() == original_file
            assert post("/api/config", {"model": "memory-model", "remember": False})["ok"] is True
            assert httpd.app.settings.model == "memory-model"
            assert path.read_bytes() == original_file
            assert post("/api/config", {"model": "saved-model", "api_key": ""})["ok"] is True
            assert json.loads(path.read_text())["model"] == "saved-model"
            assert httpd.app.settings.api_key == ""
        finally:
            httpd.shutdown()
            thread.join(timeout=3)
            httpd.server_close()

    print("PASS: 配置覆盖、校验、脱敏、不可变快照、写回及服务实例隔离")


if __name__ == "__main__":
    main()
