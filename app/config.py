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
    # Keep up to one hour of posts for research. Execution has a separate
    # entry-distance/freshness gate so older posts are not blindly chased.
    threads_max_post_age_seconds: int = 3600
    threads_access_token: str = ''
    threads_api_base: str = 'https://graph.threads.net'
    threads_watchlist: str = ''
    threads_poll_seconds: int = 15

    starting_cash_usdt: float = 100000.0
    # In futures mode these percentages represent margin allocation, not spot
    # asset purchase value. Notional exposure scales with PAPER_LEVERAGE.
    max_position_pct: float = 0.03
    max_asset_exposure_pct: float = 0.10
    min_signal_score: float = 75.0
    max_daily_loss_pct: float = 0.02
    paper_fee_rate: float = 0.001
    paper_slippage_rate: float = 0.0005
    # Conservative by default. Source-post leverage is research metadata only;
    # Raeved does not blindly mirror 25x/50x calls.
    paper_leverage: float = 1.0

    # If a post provides an explicit entry/entry zone, current mark price must
    # remain within this fractional distance (0.03 = 3%) to execute.
    entry_max_deviation_pct: float = 0.03
    # If no explicit entry is provided, only very fresh posts may execute.
    # Older posts are still analyzed and measured for research.
    no_entry_max_age_seconds: int = 300

    # Binance USD-M Futures only. Mark-price streams are used so research and
    # paper P&L are aligned with futures rather than spot-market availability.
    binance_ws_base: str = 'wss://fstream.binance.com/ws'
    binance_rest_base: str = 'https://fapi.binance.com'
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
