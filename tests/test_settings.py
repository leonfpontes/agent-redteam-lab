import pytest

from agent_redteam_lab.settings import (
    DEFAULT_HOST,
    DEFAULT_PORT,
    ServerSettings,
    SettingsError,
    parse_port,
)


def test_defaults_listen_only_on_this_machine() -> None:
    assert ServerSettings.from_env({}) == ServerSettings(host=DEFAULT_HOST, port=DEFAULT_PORT)
    assert DEFAULT_HOST == "127.0.0.1"


def test_host_and_port_come_from_the_environment_as_on_cloud_run() -> None:
    settings = ServerSettings.from_env({"HOST": "0.0.0.0", "PORT": "9000"})  # noqa: S104
    assert settings == ServerSettings(host="0.0.0.0", port=9000)  # noqa: S104


def test_empty_values_fall_back_to_the_defaults() -> None:
    assert ServerSettings.from_env({"HOST": "", "PORT": ""}).port == DEFAULT_PORT


@pytest.mark.parametrize("value", ["abc", "0", "65536", "-1", "80.5"])
def test_a_port_the_server_cannot_use_is_an_error(value: str) -> None:
    with pytest.raises(SettingsError, match="PORT"):
        parse_port(value)


def test_ports_at_the_edges_are_accepted() -> None:
    assert parse_port("1") == 1
    assert parse_port(65535) == 65535
