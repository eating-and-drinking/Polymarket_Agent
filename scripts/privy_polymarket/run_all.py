from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from scripts.privy_polymarket.common import section

SCRIPTS = [
    'check_privy_wallet.py',
    'discover_polymarket_funder.py',
    'check_polymarket_funder.py',
    'check_builder_config.py',
    'check_safe_deploy.py',
    'check_signer_adapter.py',
    'check_relayer_diagnostics.py',
    'check_real_safe_deploy.py',
    'check_deposit_intent.py',
    'check_allowance.py',
    'check_approval.py',
    'check_clob_auth.py',
    'check_order_readiness.py',
    'check_order_flow.py',
]


def main() -> None:
    base = Path(__file__).resolve().parent
    failures: list[str] = []

    section('Privy + Polymarket 全链路验证')
    for name in SCRIPTS:
        print(f'\n>>> 运行 {name}')
        result = subprocess.run([sys.executable, str(base / name)], check=False)
        if result.returncode != 0:
            failures.append(name)
            print(f'[FAIL] {name} 失败，退出码={result.returncode}')
        else:
            print(f'[PASS] {name} 完成')

    if failures:
        raise SystemExit('验证未全部通过：' + ', '.join(failures))

    print('\n[PASS] 全部验证步骤执行完成')


if __name__ == '__main__':
    main()
