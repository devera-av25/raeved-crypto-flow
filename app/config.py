from functools import lru_cache

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file='.env', env_file_encoding='utf-8', extra='ignore')

    app_env: str = 'development'
    host: str = '0.0.0.0'
    port: int = 8000
    database_path: str = './data/raeved-futures.db'

    deepseek_api_key: str = ''
    deepseek_base_url: str = 'https://api.deepseek.com'
    deepseek_model: str = 'deepseek-v4-flash'

    threads_provider: str = 'cli'
    threads_cli_path: str = 'th'
    threads_fetch_limit: int = 10
    # Sole post-age freshness policy. 3600 is intentionally permissive for
    # development; deployment can lower this (for example to 300 seconds).
    threads_max_post_age_seconds: int = 3600
    threads_access_token: str = ''
    threads_api_base: str = 'https://graph.threads.net'
    threads_watchlist: str = ''
    threads_poll_seconds: int = 15

    starting_cash_usdt: float = 100000.0
    max_position_pct: float = 0.03
    max_asset_exposure_pct: float = 0.10
    min_source_score: float = 50.0
    # Keep the legacy name as the dynamic market-viability threshold.
    min_signal_score: float = 75.0
    # Final paper-execution check after slippage/re-anchoring.
    min_execution_rr: float = 1.0
    max_daily_loss_pct: float = 0.02
    paper_fee_rate: float = 0.001
    paper_slippage_rate: float = 0.0005
    paper_leverage: float = 1.0

    entry_max_deviation_pct: float = 0.03
    # Deprecated compatibility field for older callers. It is forcibly mirrored
    # to THREADS_MAX_POST_AGE_SECONDS and is never an independent setting.
    no_entry_max_age_seconds: int = 3600

    binance_futures_ws_base: str = 'wss://fstream.binance.com/ws'
    binance_futures_rest_base: str = 'https://fapi.binance.com'
    market_symbols: str = 'btcusdt,ethusdt,solusdt,bnbusdt,xrpusdt,dogeusdt'

    analytics_snapshot_seconds: int = 15

    @model_validator(mode='after')
    def _mirror_legacy_age_alias(self):
        self.no_entry_max_age_seconds = int(self.threads_max_post_age_seconds)
        return self

    @property
    def watchlist(self) -> list[str]:
        return [x.strip().lstrip('@') for x in self.threads_watchlist.split(',') if x.strip()]

    @property
    def symbols(self) -> list[str]:
        return [x.strip().lower() for x in self.market_symbols.split(',') if x.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
