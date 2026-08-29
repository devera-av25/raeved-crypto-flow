from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file='.env', env_file_encoding='utf-8', extra='ignore')

    app_env: str = 'development'
    # Keep the unauthenticated research dashboard private by default. Container
    # deployments can explicitly opt into 0.0.0.0 through their runtime config.
    host: str = '127.0.0.1'
    port: int = 8000
    database_path: str = './data/raeved-futures.db'

    deepseek_api_key: str = ''
    deepseek_base_url: str = 'https://api.deepseek.com'
    deepseek_model: str = 'deepseek-v4-flash'
    gemini_api_key: str = ''
    gemini_model: str = 'gemini-3.5-flash-lite'
    image_analysis_enabled: bool = False
    image_execution_enabled: bool = False

    threads_provider: str = 'cli'
    threads_cli_path: str = 'th'
    threads_fetch_limit: int = 10
    threads_max_post_age_seconds: int = 3600
    entry_watch_seconds: int = 14400
    threads_access_token: str = ''
    threads_api_base: str = 'https://graph.threads.net'
    threads_watchlist: str = ''
    threads_poll_seconds: int = 15
    threads_poll_concurrency: int = 6
    contract_aliases: str = ''

    starting_cash_usdt: float = 100000.0
    max_position_pct: float = 0.03
    max_asset_exposure_pct: float = 0.10
    min_source_score: float = 50.0
    min_signal_score: float = 75.0
    min_execution_rr: float = 1.0
    max_daily_loss_pct: float = 0.02
    paper_fee_rate: float = 0.001
    paper_slippage_rate: float = 0.0005
    paper_leverage: float = 1.0
    paper_maintenance_margin_rate: float = 0.005
    execution_mode: str = 'paper'

    # Read-only Freqtrade observation / second-opinion settings.
    freqtrade_observation_enabled: bool = False
    freqtrade_api_base: str = 'http://127.0.0.1:8080/api/v1'
    freqtrade_username: str = ''
    freqtrade_password: str = ''
    freqtrade_timeframe: str = '5m'
    freqtrade_poll_seconds: int = 15
    freqtrade_poll_concurrency: int = 4
    freqtrade_min_stop_atr_multiple: float = 1.0
    freqtrade_conflict_gate_enabled: bool = False

    # Explicit Freqtrade dry-run executor. This remains off unless the operator
    # deliberately enables both Raeved and the separate Freqtrade dry-run config.
    freqtrade_dryrun_execution_enabled: bool = False
    freqtrade_dryrun_auto_authorize: bool = True
    freqtrade_dryrun_min_strength: float = 80.0
    freqtrade_dryrun_risk_budget_usdt: float = 10.0
    freqtrade_dryrun_max_stake_usdt: float = 100.0
    freqtrade_dryrun_leverage: float = 1.0
    freqtrade_dryrun_stop_atr_multiple: float = 1.0
    freqtrade_dryrun_take_profit_rr: float = 2.0
    freqtrade_dryrun_retry_delay_seconds: int = 30
    freqtrade_dryrun_max_submit_attempts: int = 2
    freqtrade_dryrun_intent_max_age_seconds: int = 300
    # Research capacity rather than a risk target. Closed-trade sample size, not
    # simultaneous positions, is what should drive strategy conclusions.
    freqtrade_dryrun_max_concurrent_trades: int = 20
    # Social-origin external mirroring is capped at max_concurrent minus this
    # reservation, preventing the social cohort from starving FT-origin research.
    freqtrade_dryrun_reserved_freqtrade_slots: int = 10
    # Research-only: when a qualifying FT signal cannot be represented as a new
    # native trade (same pair already open, native capacity full, or native state
    # unavailable), freeze it immediately as an independent shadow outcome.
    # This path never calls a Freqtrade mutation endpoint.
    freqtrade_shadow_duplicate_research_enabled: bool = True

    # Phase-6 prospective validation. This does not authorize or submit trades;
    # it freezes a separate V2 cohort beside V1. The rule thresholds themselves
    # are intentionally code-versioned in prospective_v2.py so they cannot drift
    # through runtime tuning during the validation window.
    freqtrade_v2_research_enabled: bool = True
    freqtrade_v2_research_universe: str = (
        'BTCUSDT,ETHUSDT,SOLUSDT,BNBUSDT,XRPUSDT,DOGEUSDT,ADAUSDT,LINKUSDT,'
        'AVAXUSDT,SUIUSDT,LTCUSDT,BCHUSDT,DOTUSDT,TRXUSDT,UNIUSDT,NEARUSDT,'
        'APTUSDT,ETCUSDT,FILUSDT,ATOMUSDT,AAVEUSDT,ARBUSDT,OPUSDT,INJUSDT'
    )

    entry_max_deviation_pct: float = 0.03

    binance_futures_ws_base: str = 'wss://fstream.binance.com/ws'
    binance_futures_rest_base: str = 'https://fapi.binance.com'
    market_symbols: str = 'btcusdt,ethusdt,solusdt,bnbusdt,xrpusdt,dogeusdt'

    analytics_snapshot_seconds: int = 15

    @property
    def watchlist(self) -> list[str]:
        result: list[str] = []
        seen: set[str] = set()
        for value in self.threads_watchlist.split(','):
            username = value.strip().lstrip('@')
            if not username or username.lower() in seen:
                continue
            seen.add(username.lower())
            result.append(username)
        return result

    @property
    def symbols(self) -> list[str]:
        return [x.strip().lower() for x in self.market_symbols.split(',') if x.strip()]

    @property
    def freqtrade_v2_universe_symbols(self) -> list[str]:
        result: list[str] = []
        seen: set[str] = set()
        for value in self.freqtrade_v2_research_universe.replace('\n', ',').split(','):
            symbol = ''.join(char for char in str(value or '').upper() if char.isalnum())
            if not symbol:
                continue
            if not symbol.endswith('USDT'):
                symbol = f'{symbol}USDT'
            if symbol in seen:
                continue
            seen.add(symbol)
            result.append(symbol)
        return result

    @property
    def contract_alias_map(self) -> dict[str, str]:
        result: dict[str, str] = {}
        for entry in self.contract_aliases.replace('\n', ',').split(','):
            source, separator, target = entry.partition('=')
            if not separator:
                continue
            source_asset = _asset_token(source)
            target_asset = _asset_token(target)
            if source_asset and target_asset and source_asset != target_asset:
                result[f'{source_asset}USDT'] = f'{target_asset}USDT'
        return result


def _asset_token(value: str) -> str:
    normalized = ''.join(char for char in str(value or '').upper() if char.isalnum())
    return normalized[:-4] if normalized.endswith('USDT') else normalized


@lru_cache
def get_settings() -> Settings:
    return Settings()
