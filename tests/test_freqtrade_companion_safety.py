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
    assert config['db_url'] == 'sqlite:///'
    assert 'telegram' not in config
    assert config['exchange']['key'] == '' and config['exchange']['secret'] == ''


def test_strategy_only_accepts_explicit_raeved_dryrun_intent_tags():
    strategy = (COMPANION / 'user_data' / 'strategies' / 'RaevedTechnicalObserver.py').read_text()
    assert "RAEVED_FREQTRADE_OBSERVATION_ONLY', 'true'" in strategy
    assert "RAEVED_FREQTRADE_EXECUTION_MODE', 'observe'" in strategy
    assert "startswith('raeved-intent:')" in strategy
    assert "self.config.get('dry_run') is True" in strategy
    assert "self.config.get('force_entry_enable') is True" in strategy
    assert "'breakout'" in strategy
    assert "'trend_continuation'" in strategy
    assert "raeved_signal_class" in strategy


def test_dryrun_config_is_still_non_live_localhost_only_but_force_entry_enabled():
    config = json.loads((COMPANION / 'user_data' / 'config.dryrun.json').read_text())
    assert config['dry_run'] is True
    assert config['trading_mode'] == 'futures'
    assert config['margin_mode'] == 'isolated'
    assert config['force_entry_enable'] is True
    assert config['max_open_trades'] == 20
    assert len(config['exchange']['pair_whitelist']) >= 20
    assert config['api_server']['listen_ip_address'] == '127.0.0.1'
    assert config['db_url'] == 'sqlite:///'
    assert config['exchange']['key'] == '' and config['exchange']['secret'] == ''
    assert 'telegram' not in config


def test_native_launcher_forces_freqtrade_onto_raeved_database():
    launcher = (COMPANION / 'run_native.sh').read_text()
    assert 'FREQTRADE__DB_URL' in launcher
    assert 'unify_database.py' in launcher
    assert 'RAEVED_FREQTRADE_OBSERVATION_ONLY=false' in launcher
    assert 'RAEVED_FREQTRADE_EXECUTION_MODE=dryrun' in launcher
    assert 'RAEVED_FREQTRADE_OBSERVATION_ONLY=true' in launcher
    assert 'RAEVED_FREQTRADE_EXECUTION_MODE=observe' in launcher
