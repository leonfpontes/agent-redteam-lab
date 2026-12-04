from pathlib import Path

import pytest

from agent_redteam_lab.__main__ import main
from agent_redteam_lab.settings import (
    DEFAULT_HOST,
    DEFAULT_PORT,
    LiveSettings,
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


def test_live_defaults_match_the_prototype() -> None:
    live = LiveSettings.from_env({})
    assert (live.per_ip_daily, live.customer_id, live.trusted_proxy_hops) == (5, "C-1042", 0)
    assert live.allowed_origins == () and live.data_dir is None


def test_live_settings_come_from_the_environment(tmp_path: Path) -> None:
    env = {
        "LIVE_PER_IP_DAILY": "3",
        "LIVE_SITE_DAILY": "40",
        "LIVE_CUSTOMER_ID": "C-1063",
        "DATA_DIR": str(tmp_path),
        "ALLOWED_ORIGINS": "https://demo.example.com, http://127.0.0.1:5173",
        "TRUSTED_PROXY_HOPS": "1",
    }
    assert LiveSettings.from_env(env) == LiveSettings(
        per_ip_daily=3,
        site_daily=40,
        customer_id="C-1063",
        data_dir=tmp_path,
        allowed_origins=("https://demo.example.com", "http://127.0.0.1:5173"),
        trusted_proxy_hops=1,
    )


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("LIVE_PER_IP_DAILY", "five"),
        ("LIVE_SITE_DAILY", "-1"),
        ("TRUSTED_PROXY_HOPS", "1.5"),
        ("ALLOWED_ORIGINS", "*"),
        ("ALLOWED_ORIGINS", "demo.example.com"),
    ],
)
def test_a_live_setting_the_server_cannot_use_is_an_error(name: str, value: str) -> None:
    with pytest.raises(SettingsError, match=name):
        LiveSettings.from_env({name: value})


@pytest.mark.parametrize("name", ["LIVE_PER_IP_DAILY", "LIVE_SITE_DAILY"])
def test_a_daily_cap_the_site_would_show_as_down_is_refused(name: str) -> None:
    # The front end reads a quota limit above 1000 as the service being down (d9576f0).
    assert LiveSettings.from_env({name: "1000"}) is not None
    with pytest.raises(SettingsError, match=f"{name} can be at most 1000"):
        LiveSettings.from_env({name: "1001"})


def test_serve_stops_with_code_2_on_a_bad_live_setting(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("LIVE_PER_IP_DAILY", "many")
    assert main(["serve", "--port", "8091"]) == 2
    assert "LIVE_PER_IP_DAILY" in capsys.readouterr().err


def test_serve_ignores_proxy_headers_in_uvicorn(monkeypatch: pytest.MonkeyPatch) -> None:
    # Only the app reads X-Forwarded-For, and only with TRUSTED_PROXY_HOPS; uvicorn must not
    # rewrite the client address before that.
    seen: dict[str, object] = {}
    monkeypatch.setattr("uvicorn.run", lambda app, **kw: seen.update(kw))
    assert main(["serve", "--port", "8091"]) == 0
    assert seen["proxy_headers"] is False and seen["port"] == 8091


@pytest.mark.parametrize("name", ["ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"])
def test_the_server_refuses_to_start_with_a_claude_credential(
    name: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Live mode runs on free Gemini; Claude is only for the local suite (PO decision, 03/12).
    monkeypatch.setenv(name, "sk-ant-not-a-real-key-7731")
    monkeypatch.setattr("uvicorn.run", lambda *a, **kw: pytest.fail("the server started"))
    assert main(["serve", "--port", "8091"]) == 2
    err = capsys.readouterr().err
    assert name in err and "not-a-real-key" not in err


def test_an_empty_claude_key_variable_does_not_block() -> None:
    assert ServerSettings.from_env({"ANTHROPIC_API_KEY": ""}).port == DEFAULT_PORT
