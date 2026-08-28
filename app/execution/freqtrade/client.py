from typing import Any

import httpx

from .models import FreqtradeOpenTrade, FreqtradePairFrame


class FreqtradeClientError(RuntimeError):
    pass


def _response_detail(response: httpx.Response | None) -> str:
    if response is None:
        return ''
    try:
        payload = response.json()
    except ValueError:
        payload = None
    if isinstance(payload, dict):
        for key in ('detail', 'error', 'status', 'message', 'result'):
            value = payload.get(key)
            if value not in (None, ''):
                return str(value)
        if payload:
            return str(payload)
    elif payload not in (None, ''):
        return str(payload)
    text = str(response.text or '').strip()
    return text[:1000]


class FreqtradeClient:
    """Authenticated Freqtrade REST client.

    Observation uses only GET endpoints. The two mutating methods exposed here
    are deliberately narrow and are used only by Raeved's dry-run executor:
    force-enter and force-exit. The executor independently refuses to call them
    unless Freqtrade reports ``dry_run=true`` at runtime.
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
        except httpx.HTTPStatusError as exc:
            detail = _response_detail(exc.response)
            suffix = f' - {detail}' if detail else ''
            raise FreqtradeClientError(
                f'Freqtrade GET {path} failed: HTTP {exc.response.status_code}{suffix}'
            ) from exc
        except (httpx.HTTPError, ValueError) as exc:
            raise FreqtradeClientError(f'Freqtrade GET {path} failed: {exc}') from exc

    async def _post(self, path: str, payload: dict[str, Any]) -> Any:
        if not self.configured:
            raise FreqtradeClientError('Freqtrade is not configured')
        try:
            response = await self.client.post(path, json=payload)
            response.raise_for_status()
            return response.json()
        except httpx.HTTPStatusError as exc:
            detail = _response_detail(exc.response)
            suffix = f' - {detail}' if detail else ''
            raise FreqtradeClientError(
                f'Freqtrade POST {path} failed: HTTP {exc.response.status_code}{suffix}'
            ) from exc
        except (httpx.HTTPError, ValueError) as exc:
            # A transport failure after a POST may be ambiguous. Callers must
            # reconcile /status before deciding whether a retry is safe.
            raise FreqtradeClientError(f'Freqtrade POST {path} failed: {exc}') from exc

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

    async def trade(self, trade_id: str | int) -> FreqtradeOpenTrade | None:
        payload = await self._get(f'/trade/{trade_id}')
        if not isinstance(payload, dict):
            return None
        trade = FreqtradeOpenTrade.from_api(payload)
        return trade if trade.pair else None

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

    async def force_enter_dryrun(
        self,
        *,
        pair: str,
        side: str,
        stake_amount: float,
        leverage: float,
        entry_tag: str,
        order_type: str = 'market',
    ) -> FreqtradeOpenTrade | None:
        """Submit one deliberately tagged Freqtrade force-enter request.

        Runtime dry-run verification is *not* performed here; it is owned by the
        executor immediately before every mutating request so this low-level
        client cannot accidentally mistake stale config for current bot state.
        """
        normalized_side = str(side or '').strip().lower()
        if normalized_side not in {'long', 'short'}:
            raise ValueError(f'Unsupported Freqtrade entry side: {side}')
        payload = await self._post('/forceenter', {
            'pair': str(pair),
            'side': normalized_side,
            'ordertype': str(order_type or 'market').lower(),
            'stakeamount': float(stake_amount),
            'entry_tag': str(entry_tag),
            'leverage': float(leverage),
        })
        if not isinstance(payload, dict):
            raise FreqtradeClientError('Freqtrade forceenter returned a non-object payload')
        if 'trade_id' not in payload:
            status = str(payload.get('status') or '')
            if status:
                raise FreqtradeClientError(f'Freqtrade forceenter did not create a trade: {status}')
            return None
        return FreqtradeOpenTrade.from_api(payload)

    async def force_exit_dryrun(
        self,
        *,
        trade_id: str | int,
        order_type: str = 'market',
    ) -> dict[str, Any]:
        payload = await self._post('/forceexit', {
            'tradeid': trade_id,
            'ordertype': str(order_type or 'market').lower(),
        })
        result = dict(payload) if isinstance(payload, dict) else {'status': str(payload)}
        status = str(result.get('status') or result.get('result') or '')
        if status.lower().startswith('error'):
            raise FreqtradeClientError(f'Freqtrade forceexit failed: {status}')
        return result
