from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file='.env', env_file_encoding='utf-8', extra='ignore')

    app_env: str = 'development'
    host: str = '0.0.0.0'
    port: int = 8000
    database_path: str = './data/raeved.db'

    deepseek_api_key: str = ''
    deepseek_base_url: str = 'https://api.deepseek.com'
    deepseek_model: str = 'deepseek-v4-flash'

    # threads-cli is the default MVP provider because it can read public
    # profiles anonymously. The official Meta provider remains available.
    threads_provider: str = 'cli'
    threads_cli_path: str = 'th'
    threads_fetch_limit: int = 10
    threads_max_post_age_seconds: int = 300
    threads_access_token: str = ''
    threads_api_base: str = 'https://graph.threads.net'
    threads_watchlist: str = ''
    threads_poll_seconds: int = 15

    starting_cash_usdt: float = 100000.0
    max_position_pct: float = 0.03
    max_asset_exposure_pct: float = 0.10
    min_signal_score: float = 75.0
    max_daily_loss_pct: float = 0.02
    paper_fee_rate: float = 0.001
    paper_slippage_rate: float = 0.0005

    binance_ws_base: str = 'wss://stream.binance.com:9443/ws'
    binance_rest_base: str = 'https://api.binance.com'
    market_symbols: str = 'btcusdt,ethusdt,solusdt,bnbusdt,xrpusdt,dogeusdt'

    # Research telemetry. A small periodic portfolio snapshot powers the equity
    # curve and drawdown analytics without requiring exchange/account access.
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
