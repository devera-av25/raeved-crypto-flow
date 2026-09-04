from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file='.env', env_file_encoding='utf-8', extra='ignore')

    app_env: str = 'development'
    host: str = '127.0.0.1'
    port: int = 8000
    database_path: str = './data/raeved-signals.db'

    deepseek_api_key: str = ''
    deepseek_base_url: str = 'https://api.deepseek.com'
    deepseek_model: str = 'deepseek-v4-flash'

    gemini_api_key: str = ''
    gemini_model: str = 'gemini-3.5-flash-lite'
    image_analysis_enabled: bool = True

    threads_provider: str = 'cli'
    threads_cli_path: str = 'th'
    threads_fetch_limit: int = 10
    threads_max_post_age_seconds: int = 3600
    threads_access_token: str = ''
    threads_api_base: str = 'https://graph.threads.net'
    threads_watchlist: str = ''
    threads_poll_seconds: int = 15
    threads_poll_concurrency: int = 6

    binance_futures_ws_base: str = 'wss://fstream.binance.com/ws'
    binance_futures_rest_base: str = 'https://fapi.binance.com'
    market_symbols: str = 'btcusdt,ethusdt,solusdt,bnbusdt,xrpusdt,dogeusdt'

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
        return [value.strip().lower() for value in self.market_symbols.split(',') if value.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
