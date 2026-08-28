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
    # Keep image-derived signals in research/shadow until their extraction
    # accuracy has been independently evaluated.
    image_execution_enabled: bool = False

    threads_provider: str = 'cli'
    threads_cli_path: str = 'th'
    threads_fetch_limit: int = 10
    # Sole post-age freshness policy. 3600 is intentionally permissive for
    # development; deployment can lower this (for example to 300 seconds).
    threads_max_post_age_seconds: int = 3600
    # Explicit source entry-zone plans may wait longer for a retest; market-now
    # calls still use THREADS_MAX_POST_AGE_SECONDS.
    entry_watch_seconds: int = 14400
    threads_access_token: str = ''
    threads_api_base: str = 'https://graph.threads.net'
    threads_watchlist: str = ''
    threads_poll_seconds: int = 15
    # Profile retrieval is I/O bound. A bounded pool keeps a large watchlist
    # responsive without creating an uncontrolled request burst.
    threads_poll_concurrency: int = 6
    # Explicit, operator-reviewed source ticker -> Binance USD-M asset aliases.
    # Example: BEAMAX=BEAMX
    contract_aliases: str = ''

    starting_cash_usdt: float = 100000.0
    max_position_pct: float = 0.03
    max_asset_exposure_pct: float = 0.10
    min_source_score: float = 50.0
    # Keep the legacy name as the dynamic market-viability threshold.
    min_signal_score: float = 75.0
    # Final equal-scale-out weighted R:R check after actual-fill anchoring.
    min_execution_rr: float = 1.0
    max_daily_loss_pct: float = 0.02
    paper_fee_rate: float = 0.001
    paper_slippage_rate: float = 0.0005
    paper_leverage: float = 1.0
    # Conservative simplified isolated-margin model for paper research. This is
    # not an exchange liquidation-price calculator.
    paper_maintenance_margin_rate: float = 0.005
    # Shadow evaluates all gates and records the frozen decision but never opens
    # a paper lot. Live execution is intentionally not a supported mode.
    execution_mode: str = 'paper'

    # Read-only Freqtrade strategy observation. Enabling this does NOT give
    # Raeved an order-submission path; the client currently exposes only
    # health/config/whitelist/analyzed-candle reads.
    freqtrade_observation_enabled: bool = False
    freqtrade_api_base: str = 'http://127.0.0.1:8080/api/v1'
    freqtrade_username: str = ''
    freqtrade_password: str = ''
    freqtrade_timeframe: str = '5m'
    freqtrade_poll_seconds: int = 15
    freqtrade_poll_concurrency: int = 4
    # Used only to propose a wider technical stop when the strategy exposes ATR.
    # Proposed geometry is research metadata in this phase; it is not auto-applied.
    freqtrade_min_stop_atr_multiple: float = 1.0
    # Observe is the default. When true, a direct opposite Freqtrade technical
    # assessment blocks a Raeved-originated paper/shadow entry, while neutral or
    # unavailable assessments never veto it.
    freqtrade_conflict_gate_enabled: bool = False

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
