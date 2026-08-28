def to_freqtrade_pair(symbol: str) -> str:
    """Convert Raeved's canonical USD-M symbol to CCXT/Freqtrade notation."""
    value = ''.join(char for char in str(symbol or '').upper() if char.isalnum())
    if not value.endswith('USDT') or len(value) <= 4:
        raise ValueError(f'Unsupported Raeved futures symbol: {symbol}')
    base = value[:-4]
    return f'{base}/USDT:USDT'


def to_raeved_symbol(pair: str) -> str:
    """Convert a Freqtrade USD-M USDT pair to Raeved's canonical symbol."""
    value = str(pair or '').strip().upper()
    settlement = ''
    if ':' in value:
        value, settlement = value.split(':', 1)
    if '/' not in value:
        raise ValueError(f'Unsupported Freqtrade pair: {pair}')
    base, quote = value.split('/', 1)
    if quote != 'USDT' or (settlement and settlement != 'USDT'):
        raise ValueError(f'Only USDT-settled USD-M pairs are supported: {pair}')
    base = ''.join(char for char in base if char.isalnum())
    if not base:
        raise ValueError(f'Unsupported Freqtrade pair: {pair}')
    return f'{base}USDT'
