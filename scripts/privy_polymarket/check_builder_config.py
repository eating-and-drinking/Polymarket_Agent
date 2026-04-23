from __future__ import annotations

import importlib.util
import os

from scripts.privy_polymarket.common import get_config, info, section, success, warn


def _has_module(name: str) -> bool:
    return importlib.util.find_spec(name) is not None


def main() -> None:
    section('步骤 3：验证 Builder / Relayer 前置配置')

    builder_api_key = os.getenv('POLYMARKET_BUILDER_API_KEY', '')
    builder_api_secret = os.getenv('POLYMARKET_BUILDER_API_SECRET', '')
    builder_passphrase = os.getenv('POLYMARKET_BUILDER_API_PASSPHRASE', '')
    relayer_host = os.getenv('POLYMARKET_RELAYER_HOST', 'https://relayer-v2.polymarket.com')
    chain_id = os.getenv('POLYGON_CHAIN_ID', '137')

    info('builder_api_key_configured', bool(builder_api_key))
    info('builder_api_secret_configured', bool(builder_api_secret))
    info('builder_api_passphrase_configured', bool(builder_passphrase))
    info('relayer_host', relayer_host)
    info('polygon_chain_id', chain_id)

    py_relayer = _has_module('py_builder_relayer_client')
    py_signer = _has_module('py_builder_signing_sdk')
    py_clob = _has_module('py_clob_client')

    info('python_relayer_sdk_available', py_relayer)
    info('python_signing_sdk_available', py_signer)
    info('python_clob_sdk_available', py_clob)

    if builder_api_key and builder_api_secret and builder_passphrase:
        success('Builder API 凭证已配置')
    else:
        warn('Builder API 凭证未完整配置；如果要走无需官网的 Safe / Relayer 路线，这是后续必需前提')

    if not py_relayer:
        warn('当前环境未发现可直接使用的官方 Python Builder / Relayer SDK；建议优先安装 py-builder-relayer-client 与 py_builder_signing_sdk')
    else:
        success('检测到可用的 Python Relayer/Builder 相关 SDK')

    warn('本步骤只验证前置条件，不执行真实 Safe deploy')
    success('Builder / Relayer 前置配置检查完成')


if __name__ == '__main__':
    main()
