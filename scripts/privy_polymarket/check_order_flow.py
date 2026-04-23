from __future__ import annotations

from scripts.privy_polymarket.common import get_config, info, section, success, warn


def main() -> None:
    cfg = get_config()
    section('步骤 5：验证下单链前置条件完整性')

    info('clob_url', cfg.polymarket_clob_url)
    info('wallet_id_configured', bool(cfg.privy_wallet_id))
    info('funder_configured', bool(cfg.polymarket_funder_address))
    info('signature_type', cfg.polymarket_signature_type)
    info('api_key_configured', bool(cfg.polymarket_api_key))
    info('api_secret_configured', bool(cfg.polymarket_api_secret))
    info('api_passphrase_configured', bool(cfg.polymarket_api_passphrase))
    info('market_id_configured', bool(cfg.polymarket_market_id))
    info('token_id_configured', bool(cfg.polymarket_token_id))

    missing = []
    for name, value in [
        ('PRIVY_WALLET_ID', cfg.privy_wallet_id),
        ('POLYMARKET_FUNDER_ADDRESS', cfg.polymarket_funder_address),
        ('POLYMARKET_API_KEY', cfg.polymarket_api_key),
        ('POLYMARKET_API_SECRET', cfg.polymarket_api_secret),
        ('POLYMARKET_API_PASSPHRASE', cfg.polymarket_api_passphrase),
        ('POLYMARKET_MARKET_ID', cfg.polymarket_market_id),
        ('POLYMARKET_TOKEN_ID', cfg.polymarket_token_id),
    ]:
        if not value:
            missing.append(name)

    if missing:
        warn('下单链前置条件未齐备，缺少: ' + ', '.join(missing))
        warn('当前脚本仅做 readiness 检查，不会提交真实订单')
    else:
        success('下单链所需关键配置已齐备，可以进入真实订单验证阶段')


if __name__ == '__main__':
    main()
