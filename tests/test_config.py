"""Config loading, validation and port resolution."""
import pytest

from config import Config, ConfigError, ensure_config, get_port, load_config


class TestLoadConfig:
    def test_loads_a_real_file(self, tmp_path):
        path = tmp_path / "c.yaml"
        path.write_text("network:\n  port: 1234\nencryption:\n  key: k\n")
        cfg = load_config(str(path))
        assert cfg.network.port == 1234
        assert cfg.encryption.key == "k"

    def test_missing_explicit_path_raises(self, tmp_path):
        with pytest.raises(ConfigError, match="config file not found"):
            load_config(str(tmp_path / "nope.yaml"))

    def test_missing_env_path_raises(self, tmp_path, monkeypatch):
        monkeypatch.setenv("C2_CONFIG", str(tmp_path / "nope.yaml"))
        with pytest.raises(ConfigError, match="config file not found"):
            load_config()

    def test_env_var_is_honoured(self, tmp_path, monkeypatch):
        path = tmp_path / "env.yaml"
        path.write_text("network:\n  port: 9999\nencryption:\n  key: k\n")
        monkeypatch.setenv("C2_CONFIG", str(path))
        assert load_config().network.port == 9999

    def test_explicit_path_beats_env(self, tmp_path, monkeypatch):
        env_path = tmp_path / "env.yaml"
        env_path.write_text("network:\n  port: 1111\nencryption:\n  key: k\n")
        arg_path = tmp_path / "arg.yaml"
        arg_path.write_text("network:\n  port: 2222\nencryption:\n  key: k\n")
        monkeypatch.setenv("C2_CONFIG", str(env_path))
        assert load_config(str(arg_path)).network.port == 2222

    def test_invalid_yaml_raises(self, tmp_path):
        path = tmp_path / "bad.yaml"
        path.write_text("network: [unclosed\n")
        with pytest.raises(ConfigError, match="invalid YAML"):
            load_config(str(path))

    def test_empty_file_raises(self, tmp_path):
        path = tmp_path / "empty.yaml"
        path.write_text("")
        with pytest.raises(ConfigError, match="is empty"):
            load_config(str(path))

    def test_non_mapping_root_raises(self, tmp_path):
        path = tmp_path / "list.yaml"
        path.write_text("- a\n- b\n")
        with pytest.raises(ConfigError, match="must contain a YAML mapping"):
            load_config(str(path))

    def test_scalar_section_raises(self, tmp_path):
        path = tmp_path / "scalar.yaml"
        path.write_text('network: "oops"\nencryption:\n  key: k\n')
        with pytest.raises(ConfigError, match="section 'network' must be a mapping"):
            load_config(str(path))

    def test_passing_a_config_object_names_the_fix(self):
        with pytest.raises(TypeError, match="takes a file path"):
            load_config(Config({"network": {}}))

    def test_bundled_default_is_valid(self):
        cfg = load_config()
        assert cfg.get("network", {}).get("port") == 8080
        assert cfg.get("encryption", {}).get("key")


class TestConfigAccess:
    def test_attribute_and_get_agree(self, minimal_config):
        assert minimal_config.network.port == 8080
        assert minimal_config.get("network", {}).get("port") == 8080

    def test_missing_section_is_actionable(self, minimal_config):
        with pytest.raises(ConfigError, match="config is missing section 'nope'"):
            minimal_config.nope

    def test_missing_section_still_supports_hasattr(self, minimal_config):
        assert hasattr(minimal_config, "network")
        assert not hasattr(minimal_config, "nope")
        assert getattr(minimal_config, "nope", "default") == "default"

    def test_set_creates_nested_keys(self, minimal_config):
        minimal_config.set("beacon.sleep_seconds", 5)
        assert minimal_config.beacon.sleep_seconds == 5

    def test_set_ignores_none(self, minimal_config):
        minimal_config.set("beacon.sleep_seconds", None)
        assert minimal_config.beacon.sleep_seconds == 60


class TestEnsureConfig:
    def test_config_passes_through(self, minimal_config):
        assert ensure_config(minimal_config) is minimal_config

    def test_path_is_loaded(self, tmp_path):
        path = tmp_path / "c.yaml"
        path.write_text("network:\n  port: 4321\nencryption:\n  key: k\n")
        assert ensure_config(str(path)).network.port == 4321


class TestGetPort:
    def test_override_wins(self, minimal_config):
        assert get_port(minimal_config, 9090) == 9090

    def test_falls_back_to_config(self, minimal_config):
        assert get_port(minimal_config) == 8080

    def test_default_when_absent(self):
        assert get_port(Config({})) == 8080

    @pytest.mark.parametrize("bad", ["eighty", None, [], {}])
    def test_non_integer_raises(self, bad):
        with pytest.raises(ConfigError, match="must be an integer"):
            get_port(Config({"network": {"port": bad}}))

    @pytest.mark.parametrize("bad", [-1, 65536, 99999])
    def test_out_of_range_raises(self, bad):
        with pytest.raises(ConfigError, match="between 0 and 65535"):
            get_port(Config({"network": {"port": 8080}}), bad)


class TestDomainFrontingStaysRemoved:
    """#67: the block was parsed and discarded, so it was deleted rather than wired.

    Pinned because it is the kind of key that gets re-added by reflex — a config
    block that validates cleanly and does nothing is indistinguishable from a
    feature until someone reads the code.
    """

    def test_bundled_default_has_no_domain_fronting_block(self):
        assert load_config().get("domain_fronting") is None

    def test_the_section_is_not_validated_as_a_mapping(self):
        from config.config import MAPPING_SECTIONS

        assert "domain_fronting" not in MAPPING_SECTIONS

    def test_no_module_reads_its_keys(self):
        """A re-added block must fail this, not just go quietly unread.

        Scoped to the shipping tree (`c2/`, `config/`, the entry points) — this test
        has to name the keys to look for them, so including `tests/` would always
        match itself.
        """
        import pathlib

        root = pathlib.Path(__file__).resolve().parent.parent
        keys = ("cdn_host", "real_host", "host_header")
        offenders = []
        for sub in ("c2", "config", "payloads"):
            for path in (root / sub).rglob("*.py"):
                text = path.read_text(encoding="utf-8", errors="ignore")
                hit = [k for k in keys if k in text]
                if hit:
                    offenders.append(f"{path}: {hit}")
        for name in ("run_server.py", "run_client.py", "generate_payload.py"):
            text = (root / name).read_text(encoding="utf-8", errors="ignore")
            hit = [k for k in keys if k in text]
            if hit:
                offenders.append(f"{root / name}: {hit}")
        assert not offenders, offenders

class TestPersistenceFlagsStayRemoved:
    """#123: the four enable flags were read by nothing, so they were deleted.

    Persistence is installed by an explicit `client persist <method>` command;
    a config-level enable flag had no moment to act on. The section remains for
    the default service/task names.
    """

    KEYS = ("cron", "systemd", "registry_run", "scheduled_task")

    def test_bundled_default_has_no_enable_flags(self):
        persistence = load_config().get("persistence", {})
        for key in self.KEYS:
            assert key not in persistence, key

    def test_default_names_remain(self):
        persistence = load_config().get("persistence", {})
        assert persistence.get("systemd_service_name")
        assert persistence.get("task_name")

    def test_section_is_still_validated_as_a_mapping(self):
        from config.config import MAPPING_SECTIONS

        assert "persistence" in MAPPING_SECTIONS
