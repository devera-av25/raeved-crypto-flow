import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
COMPANION = ROOT / 'freqtrade_companion'


def test_freqtrade_observer_config_is_non_live_localhost_only_and_force_entry_disabled():
    config = json.loads((COMPANION / 'user_data' / 'config.observer.json').read_text())

    assert config['dry_run'] is True
    assert config['trading_mode'] == 'futures'
    assert config['margin_mode'] == 'isolated'
    assert config['force_entry_enable'] is False
    assert config['api_server']['enabled'] is True
    assert config['api_server']['listen_ip_address'] == '127.0.0.1'
    assert 'telegram' not in config
    assert config['exchange']['key'] == ''
    assert config['exchange']['secret'] == ''
    assert all(pair.endswith('/USDT:USDT') for pair in config['exchange']['pair_whitelist'])


def test_compose_exposes_freqtrade_only_on_localhost_and_forces_observation_mode():
    compose = (COMPANION / 'docker-compose.yml').read_text()

    assert '127.0.0.1:8080:8080' in compose
    assert 'FREQTRADE__API_SERVER__LISTEN_IP_ADDRESS: "0.0.0.0"' in compose
    assert 'RAEVED_FREQTRADE_OBSERVATION_ONLY: "true"' in compose
    assert 'FREQTRADE__API_SERVER__USERNAME' in compose
    assert 'FREQTRADE__API_SERVER__PASSWORD' in compose
    assert '8080:8080\n' not in compose.replace('127.0.0.1:8080:8080\n', '')


def test_strategy_rejects_orders_by_default_while_still_emitting_entry_signals():
    strategy = (COMPANION / 'user_data' / 'strategies' / 'RaevedTechnicalObserver.py').read_text()

    assert "dataframe.loc[long_breakout, ['enter_long', 'enter_tag']]" in strategy
    assert "dataframe.loc[short_breakout, ['enter_short', 'enter_tag']]" in strategy
    assert "RAEVED_FREQTRADE_OBSERVATION_ONLY', 'true'" in strategy
    assert "return observation_only not in {'1', 'true', 'yes', 'on'}" in strategy
