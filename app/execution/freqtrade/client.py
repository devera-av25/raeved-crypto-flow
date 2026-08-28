from typing import Any

import httpx

from .models import FreqtradeOpenTrade, FreqtradePairFrame


class FreqtradeClientError(RuntimeError):
    pass


class FreqtradeClient:
    """Read-only client used for strategy assessment and opportunity observation.

    Freqtrade accepts HTTP Basic authentication on protected API endpoints. This
    client intentionally exposes no order-creation method in the observation
    phase so enabling assessment cannot accidentally place a trade.
    """

    def __init__(
        self,
        base_url: str,
        username: str,
        password: str,
        *,
        enabled: bool = False,
        timeout_seconds: float = 5.0,
    ) -> None:
        self.enabled = bool(enabled)
        self.base_url = str(base_url or '').rstrip('/')
        self.username = str(username or '')
        self.password = str(password or '')
        auth = httpx.BasicAuth(self.username, self.password) if self.username or self.password else None
        self.client = httpx.AsyncClient(
            base_url=self.base_url,
            auth=auth,
            timeout=max(0.5, float(timeout_seconds)),
        )

    @property
    def configured(self) -> bool:
        return bool(self.enabled and self.base_url and self.username and self.password)

    async def close(self) -> None:
        await self.client.aclose()

    async def _get(self, path: str, *, params: dict[str, Any] | None = None) -> Any:
        if not self.configured:
            raise FreqtradeClientError('Freqtrade assessment is not configured')
        try:
            response = await self.client.get(path, params=params)
            response.raise_for_status()
            return response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise FreqtradeClientError(f'Freqtrade GET {path} failed: {exc}') from exc

    async def ping(self) -> bool:
        if not self.configured:
            return False
        try:
            response = await self.client.get('/ping')
            response.raise_for_status()
            payload = response.json()
            return isinstance(payload, dict) and payload.get('status') == 'pong'
        except (httpx.HTTPError, ValueError):
            return False

    async def health(self) -> dict[str, Any] | None:
        payload = await self._get('/health')
        return dict(payload) if isinstance(payload, dict) else None

    async def show_config(self) -> dict[str, Any] | None:
        payload = await self._get('/show_config')
        return dict(payload) if isinstance(payload, dict) else None

    async def whitelist(self) -> list[str]:
        payload = await self._get('/whitelist')
        if not isinstance(payload, dict):
            return []
        return [str(value) for value in payload.get('whitelist') or []]

    async def status(self) -> list[FreqtradeOpenTrade]:
        """Return the bot's actual open-trade ledger from the read-only /status API."""
        payload = await self._get('/status')
        if isinstance(payload, dict):
            raw_trades = payload.get('trades') or payload.get('data') or []
        elif isinstance(payload, list):
            raw_trades = payload
        else:
            raw_trades = []

        trades: list[FreqtradeOpenTrade] = []
        for item in raw_trades:
            if not isinstance(item, dict):
                continue
            trade = FreqtradeOpenTrade.from_api(item)
            if trade.pair and trade.is_open:
                trades.append(trade)
        return trades

    async def pair_candles(self, pair: str, timeframe: str, *, limit: int = 3) -> FreqtradePairFrame:
        payload = await self._get(
            '/pair_candles',
            params={
                'pair': pair,
                'timeframe': timeframe,
                'limit': max(1, min(int(limit), 50)),
            },
        )
        if not isinstance(payload, dict):
            raise FreqtradeClientError('Freqtrade pair_candles returned a non-object payload')
        frame = FreqtradePairFrame.from_api(payload)
        if not frame.pair:
            frame = frame.model_copy(update={'pair': pair})
        if not frame.timeframe:
            frame = frame.model_copy(update={'timeframe': timeframe})
        return frame
