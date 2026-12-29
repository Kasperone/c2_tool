"""PowerShell stager generation and the deprecated alias.

The point of these tests is naming honesty: `--ps-stager` emits a download-and-run
script, never shellcode. The old `--ps-shellcode` name claimed otherwise and is kept
only as an alias.
"""
import subprocess
import sys
from pathlib import Path

import pytest


from payloads.generator import generate_ps_shellcode, generate_ps_stager

REPO_ROOT = Path(__file__).resolve().parent.parent


class TestGeneratePsStager:
    def test_writes_the_file_and_returns_its_path(self, tmp_path):
        out = tmp_path / "stager.ps1"
        result = generate_ps_stager({"c2_server": "10.0.0.5", "port": 8080}, str(out))
        assert result == str(out)
        assert out.exists()

    def test_script_downloads_and_executes(self, tmp_path):
        out = tmp_path / "s.ps1"
        generate_ps_stager({"c2_server": "localhost", "port": 8080}, str(out))
        script = out.read_text()
        assert "Invoke-WebRequest" in script
        assert "Start-Process" in script
        assert "-WindowStyle Hidden" in script

    def test_embeds_server_and_port(self, tmp_path):
        out = tmp_path / "s.ps1"
        generate_ps_stager({"c2_server": "c2.example.test", "port": 9999}, str(out))
        script = out.read_text()
        assert "http://c2.example.test:9999/payload" in script

    def test_defaults_when_config_incomplete(self, tmp_path):
        out = tmp_path / "s.ps1"
        generate_ps_stager({}, str(out))  # must not raise
        assert "http://10.0.0.1:80/payload" in out.read_text()

    def test_is_not_shellcode(self, tmp_path):
        """Guards the rename: no shellcode, no in-memory loading."""
        out = tmp_path / "s.ps1"
        generate_ps_stager({"c2_server": "localhost", "port": 8080}, str(out))
        script = out.read_text().lower()
        for marker in ("virtualalloc", "createthread", "[convert]::frombase64string", "shellcode"):
            assert marker not in script


class TestDeprecatedAlias:
    def test_alias_still_produces_a_stager(self, tmp_path):
        out = tmp_path / "alias.ps1"
        result = generate_ps_shellcode({"c2_server": "localhost", "port": 8080}, str(out))
        assert result == str(out)
        assert "Invoke-WebRequest" in out.read_text()

    def test_alias_matches_the_new_function(self, tmp_path):
        cfg = {"c2_server": "localhost", "port": 8080}
        a = generate_ps_shellcode(cfg, str(tmp_path / "a.ps1"))
        b = generate_ps_stager(cfg, str(tmp_path / "b.ps1"))
        assert Path(a).read_text() == Path(b).read_text()


class TestCli:
    def _run(self, *args):
        return subprocess.run(
            [sys.executable, "generate_payload.py", *args],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
        )

    def test_new_flag_writes_a_stager(self, tmp_path):
        out = tmp_path / "cli"
        r = self._run("--ps-stager", "-o", str(out))
        assert r.returncode == 0, r.stderr
        script = (tmp_path / "cli.ps1").read_text()
        assert "Invoke-WebRequest" in script
        # No deprecation noise on the new flag.
        assert "deprecated" not in r.stderr.lower()

    def test_old_flag_warns_but_works(self, tmp_path):
        out = tmp_path / "old"
        r = self._run("--ps-shellcode", "-o", str(out))
        assert r.returncode == 0, r.stderr
        assert "deprecated" in r.stderr.lower()
        assert (tmp_path / "old.ps1").exists()

    def test_help_advertises_the_new_name_first(self):
        r = self._run("--help")
        assert r.returncode == 0
        text = r.stdout
        assert "--ps-stager" in text
        assert "--ps-shellcode" in text
        assert text.index("--ps-stager") < text.index("--ps-shellcode")


class TestConfigOutputFormat:
    """`payload.output_format` must be the default; `--format` still wins (#122)."""

    def _config(self, tmp_path, output_format="onedir"):
        path = tmp_path / "config.yaml"
        path.write_text(
            "network: {port: 8080, c2_server: localhost}\n"
            "encryption: {key: test-key}\n"
            "payload:\n"
            f"  output_format: {output_format}\n"
            "  icon: null\n"
            "  hidden_imports: []\n"
        )
        return path

    def _run_main(self, monkeypatch, config_path, extra=()):
        import generate_payload as cli

        captured = {}

        def fake_generate(**kwargs):
            captured.update(kwargs)
            return "generated-path"

        monkeypatch.setattr(cli, "generate_payload", fake_generate)
        cli.main(["-c", str(config_path), "-o", "out", *extra])
        return captured

    def test_config_sets_the_default_format(self, tmp_path, monkeypatch):
        captured = self._run_main(monkeypatch, self._config(tmp_path, "onedir"))
        assert captured["output_format"] == "onedir"

    def test_cli_flag_overrides_config(self, tmp_path, monkeypatch):
        captured = self._run_main(
            monkeypatch, self._config(tmp_path, "onedir"), ("--format", "onefile")
        )
        assert captured["output_format"] == "onefile"

    def test_cli_flag_overrides_invalid_config(self, tmp_path, monkeypatch):
        captured = self._run_main(
            monkeypatch, self._config(tmp_path, "zip"), ("--format", "exe")
        )
        assert captured["output_format"] == "exe"

    def test_exe_when_key_and_flag_are_absent(self, tmp_path, monkeypatch):
        cfg = tmp_path / "config.yaml"
        cfg.write_text(
            "network: {port: 8080, c2_server: localhost}\n"
            "encryption: {key: test-key}\n"
            "payload: {icon: null, hidden_imports: []}\n"
        )
        captured = self._run_main(monkeypatch, cfg)
        assert captured["output_format"] == "exe"

    def test_null_config_value_falls_back_to_exe(self, tmp_path, monkeypatch):
        captured = self._run_main(monkeypatch, self._config(tmp_path, "null"))
        assert captured["output_format"] == "exe"

    def test_invalid_config_value_is_rejected(self, tmp_path, monkeypatch):
        cfg = self._config(tmp_path, "zip")
        import generate_payload as cli

        monkeypatch.setattr(cli, "generate_payload", lambda **kwargs: "generated-path")
        with pytest.raises(SystemExit) as exc:
            cli.main(["-c", str(cfg), "-o", "out"])
        assert exc.value.code == 2

    @pytest.mark.parametrize("value", ["false", "0", '""', "[]"])
    def test_falsy_invalid_config_value_is_rejected(self, tmp_path, monkeypatch, value):
        cfg = self._config(tmp_path, value)
        import generate_payload as cli

        monkeypatch.setattr(cli, "generate_payload", lambda **kwargs: "generated-path")
        with pytest.raises(SystemExit) as exc:
            cli.main(["-c", str(cfg), "-o", "out"])
        assert exc.value.code == 2
