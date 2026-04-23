from __future__ import annotations

import importlib.util
import os

from scripts.privy_polymarket.common import get_config, info, section, success, warn


def _has_module(name: str) -> bool:
    return importlib.util.find_spec(name) is not None


def main() -> None:
    cfg = get_config()
    section('步骤 4：验证 Safe deploy 就绪状态')

    info('signer_wallet_id_configured', bool(cfg.privy_wallet_id))
    info('signer_wallet_address_configured', bool(cfg.privy_wallet_address))
    info('signature_type', cfg.polymarket_signature_type)
    info('builder_api_key_configured', bool(os.getenv('POLYMARKET_BUILDER_API_KEY', '')))
    info('builder_api_secret_configured', bool(os.getenv('POLYMARKET_BUILDER_API_SECRET', '')))
    info('builder_api_passphrase_configured', bool(os.getenv('POLYMARKET_BUILDER_API_PASSPHRASE', '')))
    info('authorization_private_key_configured', bool(cfg.privy_authorization_private_key))
    info('python_relayer_sdk_available', _has_module('py_builder_relayer_client'))
    info('python_signing_sdk_available', _has_module('py_builder_signing_sdk'))
    info('execute_safe_deploy', bool(os.getenv('EXECUTE_SAFE_DEPLOY', '')))

    if cfg.polymarket_signature_type != '2':
        warn('当前 signature type 不是 2；对 Privy embedded wallet + Safe 路线通常应使用 2')
    else:
        success('signature type 已符合 Safe / GNOSIS_SAFE 路线')

    if not cfg.privy_wallet_id or not cfg.privy_wallet_address:
        warn('缺少 signer 钱包信息，无法继续验证 Safe deploy')
        return

    missing = []
    for name in ['POLYMARKET_BUILDER_API_KEY', 'POLYMARKET_BUILDER_API_SECRET', 'POLYMARKET_BUILDER_API_PASSPHRASE']:
        if not os.getenv(name, ''):
            missing.append(name)

    if missing:
        warn('Safe deploy 仍缺少 Builder 凭证: ' + ', '.join(missing))
        warn('在未补齐 Builder / Relayer 凭证前，不建议尝试无官网依赖的自动部署路线')
        return

    if not _has_module('py_builder_relayer_client') or not _has_module('py_builder_signing_sdk'):
        warn('Builder 凭证已齐备，但当前环境缺少 Python Builder / Relayer SDK')
        warn('下一步需要安装官方 SDK，或改为 Node/HTTP 封装验证真实 deploy')
        return

    try:
        from py_builder_relayer_client.client import RelayClient
        from py_builder_relayer_client.signer import Signer
        from py_builder_signing_sdk.config import BuilderConfig
        from py_builder_signing_sdk.sdk_types import BuilderApiKeyCreds
    except Exception as exc:  # pragma: no cover - runtime verification only
        warn(f'官方 Python SDK 导入失败: {exc}')
        warn('即使 pip 已安装，仍可能存在缺失依赖或环境不兼容问题')
        return

    info('relay_client_class', RelayClient.__name__)
    info('sdk_signer_class', Signer.__name__)
    info('builder_config_class', BuilderConfig.__name__)
    info('builder_creds_class', BuilderApiKeyCreds.__name__)

    warn('官方 Python Relayer SDK 默认 Signer 需要本地私钥，不是远程 signer')
    warn('当前已知 Privy 路线提供的是 wallet_id + 远程签名能力，而不是原始私钥')
    warn('因此下一步重点不是直接 deploy，而是验证是否能注入自定义 signer 适配 Privy')

    if not os.getenv('EXECUTE_SAFE_DEPLOY', ''):
        warn('当前仅验证 Safe deploy 的执行条件，不默认发起真实部署')
        warn('如需真实部署验证，请先确认 Privy signer 适配策略，再考虑开启 EXECUTE_SAFE_DEPLOY=1')
        success('Safe deploy 的 Builder 前置条件已齐备，但当前真正阻塞点是 signer 适配')
        return

    warn('已开启 EXECUTE_SAFE_DEPLOY，但在完成 Privy 远程 signer 适配前，仍不应直接调用官方 deploy()')
    warn('下一轮需要补充：自定义 signer 接口验证 + RelayClient 注入方式 + deploy() 调用 + proxyAddress 回写')
    success('Safe deploy 入口已准备，但当前仍处于 signer 适配验证阶段')


if __name__ == '__main__':
    main()
