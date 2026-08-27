from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file='.env', env_file_encoding='utf-8', extra='ignore')

    app_env: str = 'development'
    host: str = '0.0.0.0'
    port: int = 8000
    # Separate futures-only experiment data from any earlier spot paper rows.
    database_path: str = './data/raeved-futures.db'

    deepseek_api_key: str = ''
    deepseek_base_url: str = 'https://api.deepseek.com'
    deepseek_model: str = 'deepseek-v4-flash'

    threads_provider: str = 'cli'
    threads_cli_path: str = 'th'
    threads_fetch_limit: int = 10
    threads_max_post_age_seconds: int = 3600
    threads_access_token: str = ''
    threads_api_base: str = 'https://graph.threads.net'
    threads_watchlist: str = ''
    threads_poll_seconds: int = 15

    starting_cash_usdt: float = 100000.0
    # Futures margin-allocation limits. Notional exposure scales with leverage.
    max_position_pct: float = 0.03
    max_asset_exposure_pct: float = 0.10
    # The source score is a semantic-trust floor only. It must not primarily
    # measure whether the author supplied Entry/TP/SL; Raeved can derive those.
    min_source_score: float = 50.0
    # Keep the legacy setting name as the dynamic market-viability threshold so
    # existing .env files and dashboard settings remain backwards compatible.
    min_signal_score: float = 75.0
    max_daily_loss_pct: float = 0.02
    paper_fee_rate: float = 0.001
    paper_slippage_rate: float = 0.0005
    paper_leverage: float = 1.0

    entry_max_deviation_pct: float = 0.03
    no_entry_max_age_seconds: int = 300

    # Futures-specific names intentionally ignore any old BINANCE_REST_BASE /
    # BINANCE_WS_BASE spot settings left in a developer's local .env.
    binance_futures_ws_base: str = 'wss://fstream.binance.com/ws'
    binance_futures_rest_base: str = 'https://fapi.binance.com'
    market_symbols: str = 'btcusdt,ethusdt,solusdt,bnbusdt,xrpusdt,dogeusdt'

    analytics_snapshot_seconds: int = 15

    @property
    def watchlist(self) -> list[str]:
        return [x.strip().lstrip('@') for x in self.threads_watchlist.split(',') if x.strip()]

    @property
    def symbols(self) -> list[str]:
        return [x.strip().lower() for x in self.market_symbols.split(',') if x.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
