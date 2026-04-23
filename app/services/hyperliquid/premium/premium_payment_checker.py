"""会员支付检查器 - (Web3.py + BSC RPC)"""
import asyncio
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import List, Dict, Optional
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import and_, select, text
from web3 import Web3
from web3.middleware.proof_of_authority import ExtraDataToPOAMiddleware
from web3 import AsyncWeb3, AsyncHTTPProvider

from app.core.database import get_db, AsyncSessionLocal
from app.core.redis_client import redis_client
from app.models.hyperliquid_premium import HLPremiumOrder, HLPremiumPlan
from app.models.hyperliquid_models import HLUser
from app.services.hyperliquid.premium.premium_amount_manager import amount_manager
from app.utils.logger import setup_logger

logger = setup_logger(__name__)

class PremiumPaymentCheckerFinal:
    """会员支付检查器"""

    # ERC20 Transfer 事件签名哈希（topic0）
    TRANSFER_TOPIC = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"

    def __init__(self):
        self.usdt_contract = "0x55d398326f99059ff775485246999027b3197955"
        self.usdt_decimals = 18
        
        self.last_log_state = {
            'pending_count': -1,
            'active_pending_count': -1,
            'last_error': None
        }
        
        # BSC RPC节点列表（按稳定性排序，publicnode/ankr 限额更高放前面）
        self.bsc_rpc_urls = [
            "https://bsc-rpc.publicnode.com",
            "https://bsc-dataseed.binance.org/",
            "https://bsc-dataseed1.defibit.io/",
            "https://bsc-dataseed1.ninicoin.io/",
            "https://bsc.rpc.blxrbdn.com/",
        ]
        
        # Web3连接
        self.w3 = None
        self.current_rpc_index = 0
        self._available_rpc_indices: List[int] = []
        # BSC 连接已移除，延迟到 initialize() 中异步初始化（避免阻塞 FastAPI 启动）

        # 查询配置
        self.query_extra_minutes = 10    # 在订单有效期基础上额外冗余的分钟数
        self.check_interval = 15         # 15秒检查频率
        self.tolerance_usdt = 0.0        # 精确匹配，不允许容差

        # RPC 并发控制信号量（在 __init__ 中直接初始化，无需等待 event loop）
        self._rpc_semaphore: asyncio.Semaphore = asyncio.Semaphore(10)

        # 区块时间戳缓存（实例级别，跨地址复用，定期清理）
        self._block_ts_cache: Dict[int, int] = {}
        self._block_ts_cache_time: float = time.time()
        self._block_ts_cache_ttl: int = 300  # 5分钟清理一次

        # Redis键名
        self.redis_key_service_running = "payment_checker_final:service_running"
        self.redis_key_last_check = "payment_checker_final:last_check"
        self.redis_key_stats = "payment_checker_final:stats"
        self.redis_key_trigger = "payment_checker_final:trigger_time"

    @staticmethod
    def _redis_value_to_str(value, default=None):
        """兼容 Redis 返回值类型（bytes/str/int/float）。"""
        if value is None:
            return default
        if isinstance(value, bytes):
            return value.decode()
        return str(value)

    async def initialize(self) -> None:
        """延迟初始化 BSC 连接，在 lifespan 中调用，不阻塞 import"""
        await self._init_web3_connection()

    async def _init_web3_connection(self):
        """初始化Web3连接，连接第一个可用节点"""
        logger.debug(f"开始初始化Web3连接，共{len(self.bsc_rpc_urls)}个RPC节点")
        # 关闭旧连接，避免 aiohttp.ClientSession leak
        if self.w3 is not None:
            await self.w3.provider.disconnect()
        self.w3 = None
        self._available_rpc_indices = []

        for i, rpc_url in enumerate(self.bsc_rpc_urls):
            w3 = None
            try:
                w3 = AsyncWeb3(AsyncHTTPProvider(rpc_url, request_kwargs={'timeout': 10}))
                w3.middleware_onion.inject(ExtraDataToPOAMiddleware, layer=0)
                if await w3.is_connected():
                    await w3.eth.block_number  # 验证节点真实可用
                    self._available_rpc_indices.append(i)
                    logger.debug(f"RPC节点可用 [{i+1}/{len(self.bsc_rpc_urls)}]: {rpc_url}")
                    # 仅保留第一个可用节点作为主连接，其余探测连接在 finally 中关闭
                    if self.w3 is None:
                        self.w3 = w3
                        w3 = None  # 转移所有权，避免 finally 关闭主连接
                        self.current_rpc_index = i
                        logger.info(f"BSC RPC连接成功: {rpc_url}")
                else:
                    logger.warning(f"RPC节点无响应，跳过: {rpc_url}")
            except Exception as e:
                logger.warning(f"RPC节点不可用，跳过 {rpc_url}: {e}")
            finally:
                if w3 is not None:
                    try:
                        await w3.provider.disconnect()
                    except Exception:
                        pass

        if not self._available_rpc_indices:
            logger.error("所有BSC RPC节点连接失败！")
            raise Exception("无法连接BSC网络")

        logger.info(f"BSC RPC初始化完成: {len(self._available_rpc_indices)}/{len(self.bsc_rpc_urls)} 个节点可用")

    async def _switch_rpc(self) -> bool:
        """切换到下一个可用RPC节点，返回是否切换成功"""
        if not self._available_rpc_indices:
            return False

        # 在可用节点列表中找当前节点的位置，切换到下一个
        try:
            pos = self._available_rpc_indices.index(self.current_rpc_index)
            next_pos = (pos + 1) % len(self._available_rpc_indices)
        except ValueError:
            next_pos = 0

        next_index = self._available_rpc_indices[next_pos]
        if next_index == self.current_rpc_index:
            return False  # 只有一个可用节点，无法切换

        rpc_url = self.bsc_rpc_urls[next_index]
        try:
            w3 = AsyncWeb3(AsyncHTTPProvider(rpc_url, request_kwargs={'timeout': 10}))
            w3.middleware_onion.inject(ExtraDataToPOAMiddleware, layer=0)
            if await w3.is_connected():
                # 关闭旧连接，避免 aiohttp.ClientSession leak
                if self.w3 is not None:
                    await self.w3.provider.disconnect()
                self.w3 = w3
                self.current_rpc_index = next_index
                logger.info(f"已切换RPC节点: {rpc_url}")
                return True
            return False
        except Exception as e:
            logger.warning(f"切换RPC节点失败 {rpc_url}: {e}")
            # 从可用列表中移除这个节点（确保不重复落到死节点）
            self._available_rpc_indices = [idx for idx in self._available_rpc_indices if idx != next_index]
            return False
    
    
    async def get_pending_orders(self, db: AsyncSession) -> List[HLPremiumOrder]:
        """获取所有待处理的订单"""
        try:
            result = await db.execute(
                select(HLPremiumOrder).filter(
                    and_(
                        HLPremiumOrder.status == "pending",
                        HLPremiumOrder.expires_at > datetime.utcnow()
                    )
                )
            )
            orders = result.scalars().all()
            # 预先加载所有需要的属性，避免后续访问时触发懒加载
            for order in orders:
                _ = order.id
                _ = order.order_id
                _ = order.user_id
                _ = order.payment_address
                _ = order.payment_amount
                _ = order.created_at
                _ = order.expires_at
            return orders
        except Exception as e:
            logger.exception(f"获取待处理订单失败: {e}")
            return []

    async def _get_block_timestamp(self, block_num: int) -> int:
        """获取区块时间戳，优先从实例缓存读取"""
        # 定期清理过期缓存
        if time.time() - self._block_ts_cache_time > self._block_ts_cache_ttl:
            self._block_ts_cache.clear()
            self._block_ts_cache_time = time.time()
            logger.debug("区块时间戳缓存已清理")

        if block_num not in self._block_ts_cache:
            block_info = await self.w3.eth.get_block(block_num)
            self._block_ts_cache[block_num] = int(block_info['timestamp'])

        return self._block_ts_cache[block_num]

    async def _get_block_timestamp_with_w3(self, w3: AsyncWeb3, block_num: int) -> int:
        """使用指定连接获取区块时间戳，并复用实例缓存"""
        if time.time() - self._block_ts_cache_time > self._block_ts_cache_ttl:
            self._block_ts_cache.clear()
            self._block_ts_cache_time = time.time()
            logger.debug("区块时间戳缓存已清理")

        if block_num not in self._block_ts_cache:
            block_info = await w3.eth.get_block(block_num)
            self._block_ts_cache[block_num] = int(block_info['timestamp'])

        return self._block_ts_cache[block_num]

    def _addr_to_topic(self, addr: str) -> str:
        """地址转 topic（补零到32字节）"""
        return "0x" + addr.lower().replace("0x", "").zfill(64)

    async def _query_single_address(self, addr: str, from_block: int, to_block: int, preferred_rpc_index: int = -1) -> List[Dict]:
        """用 eth_getLogs 查询单个地址的 USDT Transfer 事件"""
        async with self._rpc_semaphore:
            available_indices = list(self._available_rpc_indices)
            if not available_indices:
                return []

            # 优先节点：外部指定 > current_rpc_index
            preferred = preferred_rpc_index if preferred_rpc_index in available_indices else self.current_rpc_index
            try:
                start_pos = available_indices.index(preferred)
            except ValueError:
                start_pos = 0

            ordered_indices = available_indices[start_pos:] + available_indices[:start_pos]

            for attempt, rpc_index in enumerate(ordered_indices, start=1):
                w3 = None
                try:
                    rpc_url = self.bsc_rpc_urls[rpc_index]
                    w3 = AsyncWeb3(AsyncHTTPProvider(rpc_url, request_kwargs={'timeout': 10}))
                    w3.middleware_onion.inject(ExtraDataToPOAMiddleware, layer=0)
                    if not await w3.is_connected():
                        raise ConnectionError(f"RPC not connected: {rpc_url}")

                    logs = await w3.eth.get_logs({
                        "fromBlock": from_block,
                        "toBlock": to_block,
                        "address": Web3.to_checksum_address(self.usdt_contract),
                        "topics": [self.TRANSFER_TOPIC, None, self._addr_to_topic(addr)],
                    })
                    result = []
                    for log in logs:
                        try:
                            block_num = log['blockNumber']
                            ts = await self._get_block_timestamp_with_w3(w3, block_num)
                            result.append({
                                "timeStamp": str(ts),
                                "hash": log['transactionHash'].hex(),
                                "from": "0x" + log['topics'][1].hex()[-40:],
                                "to": addr,
                                "value": str(int(log['data'].hex(), 16)) if log['data'] and log['data'].hex() else "0",
                                "blockNumber": str(block_num),
                                "confirmations": str(to_block - block_num),
                            })
                        except Exception as e:
                            logger.warning(f"解析log失败 addr={addr[:10]}: {e}")
                    return result
                except Exception as e:
                    err_str = str(e)
                    is_rate_limit = "-32005" in err_str or "limit exceeded" in err_str.lower()
                    if attempt < len(ordered_indices):
                        logger.debug(f"查询地址 {addr[:10]} 节点{rpc_index}失败，切换下一节点 (attempt {attempt}/{len(ordered_indices)}): {e}")
                        backoff = 3.0 if is_rate_limit else 0.5
                        await asyncio.sleep(backoff)
                    else:
                        logger.warning(f"查询地址 {addr[:10]} 所有节点均失败 (attempt {attempt}/{len(ordered_indices)}): {e}")
                finally:
                    if w3 is not None:
                        try:
                            await w3.provider.disconnect()
                        except Exception:
                            pass
            return []

    async def query_all_addresses_transactions(
        self, addresses: List[str], from_block: int
    ) -> Dict[str, List[Dict]]:
        """并发查询所有收款地址的 USDT Transfer 事件，按地址分组返回"""
        if not self.w3 or not await self.w3.is_connected():
            logger.warning("Web3连接断开，正在重新连接...")
            await self._init_web3_connection()

        to_block = await self.w3.eth.block_number
        logger.debug(f"并发查询区块范围: {from_block} - {to_block} ({to_block - from_block}块), 地址数:{len(addresses)}")

        tasks = [self._query_single_address(addr, from_block, to_block) for addr in addresses]
        results_list = await asyncio.gather(*tasks, return_exceptions=True)

        result: Dict[str, List[Dict]] = {}
        total = 0
        for addr, res in zip(addresses, results_list):
            if isinstance(res, Exception):
                logger.error(f"地址 {addr[:10]} 查询异常: {res}", exception=res)
                result[addr.lower()] = []
            else:
                result[addr.lower()] = res
                total += len(res)

        logger.debug(f"并发查询完成: {len(addresses)}个地址，共命中{total}笔")
        return result
    
    async def match_transactions_to_orders(
        self,
        transactions: List[Dict],
        orders: List[HLPremiumOrder],
        db: AsyncSession
    ) -> int:
        """批量匹配交易和订单"""
        if not transactions or not orders:
            logger.debug(f"跳过匹配: 交易数={len(transactions) if transactions else 0}, 订单数={len(orders) if orders else 0}")
            return 0

        # 批量预查所有 tx_hash，避免每笔交易单独查库（N次查询 → 1次查询）
        # 失败时设为 None，触发 _find_matching_transaction 内部降级为逐条查库
        all_tx_hashes = [tx["hash"] for tx in transactions]
        used_in_db: Optional[set] = None
        try:
            result = await db.execute(
                text("SELECT tx_hash FROM hl_premium_orders WHERE tx_hash = ANY(:hashes)"),
                {"hashes": all_tx_hashes}
            )
            rows = result.fetchall()
            used_in_db = {row[0] for row in rows}
            logger.debug(f"批量预查 tx_hash: {len(all_tx_hashes)}笔交易中 {len(used_in_db)}笔已使用")
        except Exception as e:
            logger.warning(f"批量预查 tx_hash 失败，降级为逐条查询: {e}")
            # used_in_db 保持 None，_find_matching_transaction 会走逐条查库分支

        matched_orders = []
        used_tx_hashes: set = set()  # 本周期内已被匹配的 tx_hash，防止同金额多订单重复抢同一笔交易

        for order in orders:
            try:
                matched_tx = await self._find_matching_transaction(
                    order, transactions, db, used_tx_hashes, used_in_db
                )
                if matched_tx:
                    matched_orders.append((order, matched_tx))
                    used_tx_hashes.add(matched_tx["hash"])
            except Exception as e:
                logger.exception(f"匹配订单异常: 订单{order.order_id[:8]} 错误: {e}")
                continue

        if matched_orders:
            return await self._batch_update_matched_orders(matched_orders, db)
        return 0
    
    async def _find_matching_transaction(
        self,
        order: HLPremiumOrder,
        transactions: List[Dict],
        db: AsyncSession = None,
        exclude_hashes: set = None,
        used_in_db: set = None,
    ) -> Optional[Dict]:
        """找到匹配的交易"""
        # 订单已完成，无需匹配
        if order.status == "completed":
            logger.warning(f"订单 {order.order_id} 已完成，跳过匹配")
            return None

        target_amount_decimal = Decimal(order.payment_amount)
        target_amount_wei = int(target_amount_decimal * Decimal(10 ** self.usdt_decimals))

        order_created_at = order.created_at
        order_expires_at = order.expires_at
        if order_created_at.tzinfo is None:
            order_created_at = order_created_at.replace(tzinfo=timezone.utc)
        if order_expires_at.tzinfo is None:
            order_expires_at = order_expires_at.replace(tzinfo=timezone.utc)

        for tx in transactions:
            tx_hash = tx["hash"]

            # 第一层：本周期内已被其他订单匹配的交易，直接跳过
            if exclude_hashes and tx_hash in exclude_hashes:
                logger.debug(f"跳过本周期已匹配交易 {tx_hash[:10]}...")
                continue

            # 第二层：批量预查结果（内存判断，无需查库）
            if used_in_db is not None:
                if tx_hash in used_in_db:
                    logger.debug(f"跳过已使用交易(预查) {tx_hash[:10]}...")
                    continue
            else:
                # 降级：逐条查库
                if db is None:
                    logger.error("数据库连接未传入，无法检查交易重复")
                    continue
                try:
                    result = await db.execute(
                        text("SELECT order_id FROM hl_premium_orders WHERE tx_hash = :tx_hash LIMIT 1"),
                        {"tx_hash": tx_hash}
                    )
                    existing_order = result.fetchone()
                    if existing_order:
                        logger.debug(f"跳过已使用交易(逐查) {tx_hash[:10]}... (订单:{existing_order[0][:8]})")
                        continue
                except Exception as e:
                    logger.exception(f"查询 tx_hash 失败: {e}")
                    continue

            try:
                tx_amount_wei = int(tx["value"])
                amount_diff = abs(tx_amount_wei - target_amount_wei)

                if amount_diff != 0:
                    logger.debug(f"金额不匹配: 期望={float(target_amount_decimal)} 实际={tx_amount_wei / (10 ** self.usdt_decimals)}")
                    continue

                tx_time = datetime.fromtimestamp(int(tx["timeStamp"]), tz=timezone.utc)

                if not (order_created_at <= tx_time <= order_expires_at):
                    logger.debug(f"时间不匹配: 订单{order.order_id[:8]} 交易时间={tx_time} 有效期=[{order_created_at} ~ {order_expires_at}]")
                    continue

                if tx["to"].lower() != order.payment_address.lower():
                    logger.debug(f"地址不匹配: 订单{order.order_id[:8]} 期望={order.payment_address} 实际={tx['to']}")
                    continue

                # 第三层：Redis SET NX 分布式锁，防止多进程/多实例并发抢同一笔交易
                redis_lock_key = f"tx_matching_lock:{tx_hash}"
                try:
                    lock_acquired = await redis_client.set(
                        redis_lock_key, order.order_id, nx=True, ex=60
                    )
                    if not lock_acquired:
                        existing_lock = await redis_client.get(redis_lock_key)
                        holder = self._redis_value_to_str(existing_lock, "unknown")
                        logger.warning(f"交易 {tx_hash[:10]} 已被订单 {holder[:8]} 持有Redis锁，跳过")
                        continue
                except Exception as e:
                    logger.warning(f"Redis锁操作失败，降级继续: {e}")
                    # Redis 不可用时不阻断流程，依赖数据库唯一索引兜底

                logger.info(f"找到匹配交易! 订单:{order.order_id[:8]} 交易:{tx_hash[:10]}")
                return tx

            except Exception as e:
                logger.exception(f"匹配异常: 订单{order.order_id[:8]} 交易{tx.get('hash', 'unknown')[:10]} 错误: {e}")
                continue

        logger.debug(f"订单{order.order_id[:8]}匹配失败: 期望{float(target_amount_decimal)}USDT, 可用{len(transactions)}笔交易")
        return None
    
    async def _batch_update_matched_orders(
        self,
        matched_orders: List[tuple],
        db: AsyncSession
    ) -> int:
        """批量更新匹配成功的订单"""
        if not matched_orders:
            return 0

        logger.info(f"开始批量更新 {len(matched_orders)} 个匹配订单")

        try:
            # 收集所有需要更新的数据
            user_updates = []
            amount_releases = []
            committed_txs = []

            for order, tx in matched_orders:
                tx_time = datetime.fromtimestamp(int(tx["timeStamp"]), tz=timezone.utc)

                # 再次检查订单状态，防止并发更新
                await db.refresh(order)
                if order.status == "completed":
                    logger.warning(f"订单 {order.order_id[:8]} 已被其他进程处理，跳过")
                    continue

                # 再次检查tx_hash是否已被使用
                existing_result = await db.execute(
                    text("SELECT 1 FROM hl_premium_orders WHERE tx_hash = :tx_hash AND order_id != :order_id LIMIT 1"),
                    {"tx_hash": tx["hash"], "order_id": order.order_id}
                )
                existing = existing_result.fetchone()

                if existing:
                    logger.warning(f"交易 {tx['hash'][:10]} 已被其他订单使用，跳过")
                    continue

                # 更新订单信息
                order.status = "completed"
                order.tx_hash = tx["hash"]
                order.paid_at = tx_time
                order.address_locked = False  # 释放地址锁定

                # 准备用户更新信息
                user_result = await db.execute(select(HLUser).filter(HLUser.id == order.user_id))
                user = user_result.scalars().first()
                plan_result = await db.execute(select(HLPremiumPlan).filter(HLPremiumPlan.id == order.plan_id))
                plan = plan_result.scalars().first()
                
                if user and plan:
                    current_time = datetime.now(timezone.utc)
                    # 统一时区，防止 naive/aware 比较抛 TypeError
                    user_expires = None
                    if user.premium_expires_at:
                        user_expires = user.premium_expires_at if user.premium_expires_at.tzinfo else user.premium_expires_at.replace(tzinfo=timezone.utc)
                    if user_expires and user_expires > current_time:
                        new_expires_at = user_expires + timedelta(days=plan.duration_days)
                    else:
                        new_expires_at = current_time + timedelta(days=plan.duration_days)
                    
                    # 在同一事务中更新用户会员状态
                    user.is_premium = True
                    user.premium_expires_at = new_expires_at
                    
                    user_updates.append({
                        'user_id': user.id,
                        'new_expires_at': new_expires_at,
                        'order_id': order.order_id
                    })
                
                amount_releases.append(order.payment_amount)
                committed_txs.append(tx["hash"])
            
            # 一次性提交所有更新（订单+用户会员）
            await db.commit()
            logger.debug(f"事务提交成功: {len(user_updates)}个订单和用户更新")

            # 记录用户会员更新日志
            for update_info in user_updates:
                logger.info(f"用户 {update_info['user_id']} 会员已更新至 {update_info['new_expires_at']}")

            # 发放邀请提成
            await self._grant_invite_commissions(user_updates, db)

            # 批量释放金额锁定
            if amount_releases:
                await self._batch_release_amount_locks(amount_releases)

            # 释放已成功提交的交易的 Redis 匹配锁
            for tx_hash in committed_txs:
                try:
                    await redis_client.delete(f"tx_matching_lock:{tx_hash}")
                except Exception:
                    pass
            
            return len(user_updates)
            
        except Exception as e:
            logger.exception(f"批量更新订单失败: {e}")
            await db.rollback()
            for order, tx in matched_orders:
                try:
                    await redis_client.delete(f"tx_matching_lock:{tx['hash']}")
                except Exception:
                    pass
            return 0
    
    
    async def _batch_release_amount_locks(self, amounts: List[str]):
        """批量释放金额锁定"""
        try:
            logger.info(f"批量释放 {len(amounts)} 个金额锁定")

            # 并发释放所有金额锁定
            tasks = []
            for amount in amounts:
                task = asyncio.create_task(amount_manager.release_amount_lock(amount))
                tasks.append(task)
            
            await asyncio.gather(*tasks, return_exceptions=True)
            logger.info(f"批量释放金额锁定完成: {len(amounts)}个")
            
        except Exception as e:
            logger.exception(f"批量释放金额锁定失败: {e}")

    async def _grant_invite_commissions(self, user_updates: List[dict], db: AsyncSession):
        """发放邀请提成"""
        try:
            from app.services.hyperliquid.invite import get_invite_service
            from app.core.database import SessionLocal

            # InviteService 是同步服务，必须使用同步 Session，不能传入 AsyncSession
            sync_db = SessionLocal()
            try:
                invite_service = get_invite_service(sync_db)

                # 检查邀请功能是否启用
                if not await asyncio.to_thread(invite_service.is_invite_enabled):
                    return

                for update_info in user_updates:
                    user_id = update_info['user_id']
                    order_id = update_info.get('order_id')

                    # 查找被邀请人的邀请关系（在线程中运行同步查询）
                    invite_relation = await asyncio.to_thread(invite_service.get_invite_relation, user_id)
                    if not invite_relation:
                        continue

                    # 获取订单金额（用异步 db 查询已提交的数据）
                    order_result = await db.execute(select(HLPremiumOrder).filter(HLPremiumOrder.order_id == order_id))
                    order = order_result.scalars().first()
                    if not order:
                        continue

                    order_amount = float(order.original_price)

                    # 计算提成
                    commission = await asyncio.to_thread(invite_service.calculate_commission, order_amount)

                    # 发放提成
                    await asyncio.to_thread(
                        invite_service.grant_commission,
                        inviter_id=invite_relation.inviter_id,
                        amount=commission,
                        order_id=order.id,
                        invited_id=user_id
                    )

                    logger.info(f"用户 {user_id} 购买会员，邀请人 {invite_relation.inviter_id} 获得提成 {commission} USDT")
            finally:
                sync_db.close()

        except Exception as e:
            logger.exception(f"发放邀请提成失败: {e}")

    
    async def expire_old_orders(self, db: AsyncSession) -> int:
        """处理过期订单"""
        try:
            # 使用 naive datetime 进行比较，避免时区问题
            current_time = datetime.utcnow()
            if current_time.tzinfo is not None:
                current_time = current_time.replace(tzinfo=None)

            result = await db.execute(
                select(HLPremiumOrder).filter(
                    and_(
                        HLPremiumOrder.status == "pending",
                        HLPremiumOrder.expires_at <= current_time
                    )
                )
            )
            expired_orders = result.scalars().all()

            expired_count = 0
            for order in expired_orders:
                order.status = "expired"
                order.address_locked = False  # 释放地址锁定
                # 释放金额锁定（保留兼容）
                await amount_manager.release_amount_lock(order.payment_amount)
                expired_count += 1

            if expired_orders:
                await db.commit()
                logger.info(f"标记 {expired_count} 个订单为过期")
            
            return expired_count
            
        except Exception as e:
            logger.exception(f"处理过期订单失败: {e}")
            await db.rollback()
            return 0
    
    async def get_active_payment_addresses(self, db: AsyncSession) -> List[str]:
        """获取所有有活跃订单的收款地址"""
        try:
            result = await db.execute(
                select(HLPremiumOrder.payment_address).filter(
                    HLPremiumOrder.status == "pending"
                ).distinct()
            )
            addresses = result.scalars().all()
            return [addr for addr in addresses if addr]
        except Exception as e:
            logger.exception(f"获取活跃地址失败: {e}")
            return []
    
    async def run_single_check_cycle(self, db: AsyncSession = None) -> dict:
        """运行一次检查周期"""
        if db is None:
            db = AsyncSessionLocal()
            should_close_db = True
        else:
            should_close_db = False
        stats = {
            "checked_addresses": 0,
            "found_transactions": 0,
            "matched_orders": 0,
            "expired_orders": 0,
            "total_pending_orders": 0
        }

        try:
            # 1. 先获取待处理订单（必须在 expire_old_orders 之前，防止临界付款被漏单）
            pending_orders = await self.get_pending_orders(db)
            stats["total_pending_orders"] = len(pending_orders)

            # 2. 处理过期订单（在匹配之后，避免刚好到期的订单被提前过期）
            stats["expired_orders"] = await self.expire_old_orders(db)

            if not pending_orders:
                logger.debug("没有待处理订单，暂停检查")
                return stats

            # 3. 获取需要查询的地址
            active_addresses = await self.get_active_payment_addresses(db)
            stats["checked_addresses"] = len(active_addresses)

            if not active_addresses:
                logger.warning("没有活跃的收款地址")
                return stats

            # 4. 动态计算查询区块窗口：从最早订单创建时间起，额外冗余 query_extra_minutes
            earliest_created = min(
                (o.created_at if o.created_at.tzinfo else o.created_at.replace(tzinfo=timezone.utc))
                for o in pending_orders
            )
            window_minutes = (datetime.now(timezone.utc) - earliest_created).total_seconds() / 60
            window_minutes += self.query_extra_minutes  # 冗余10分钟
            blocks_per_minute = 60 // 3  # BSC 约3秒出一个块
            latest_block = await self.w3.eth.block_number
            from_block = max(0, latest_block - int(window_minutes * blocks_per_minute))
            logger.debug(f"动态查询窗口: {window_minutes:.1f}分钟, from_block={from_block}")

            # 5. 并发查询所有地址的交易，按地址分组
            tx_by_address = await self.query_all_addresses_transactions(active_addresses, from_block)
            total_transactions = sum(len(v) for v in tx_by_address.values())
            stats["found_transactions"] = total_transactions

            # 6. 按地址批量匹配订单
            total_matched = 0
            for address in active_addresses:
                transactions = tx_by_address.get(address.lower(), [])
                address_orders = [o for o in pending_orders if o.payment_address.lower() == address.lower()]
                if transactions and address_orders:
                    matched = await self.match_transactions_to_orders(transactions, address_orders, db)
                    total_matched += matched

            stats["matched_orders"] = total_matched

            # 7. 更新统计
            await self._update_stats(stats)

            if total_matched > 0 or stats.get('expired_orders', 0) > 0:
                logger.info(f"检查完成: {len(pending_orders)}订单 {total_transactions}交易 {total_matched}匹配 {stats.get('expired_orders', 0)}过期")
            elif total_transactions > 0:
                logger.debug(f"检查完成: {len(pending_orders)}订单 {total_transactions}交易 0匹配")

        except Exception as e:
            logger.exception(f"支付检查周期失败: {e}")
            if should_close_db:
                await db.rollback()
        finally:
            if should_close_db:
                try:
                    await db.commit()
                except Exception:
                    await db.rollback()
                finally:
                    await db.close()

        return stats
    
    async def _update_stats(self, stats: dict):
        """更新运行统计"""
        try:
            stats_data = {
                **stats,
                "last_check_time": datetime.now(timezone.utc).isoformat(),
                "service_status": "running"
            }
            await redis_client.setex(self.redis_key_stats, 3600, str(stats_data))
        except Exception as e:
            logger.exception(f"更新统计失败: {e}")
    
    async def should_continue_running(self, db: AsyncSession) -> bool:
        """判断是否应该继续运行（有pending订单就运行，包括过期的）"""
        try:
            # 一次查询所有pending订单，避免重复查询
            current_time = datetime.now(timezone.utc)

            result = await db.execute(
                select(HLPremiumOrder).filter(HLPremiumOrder.status == "pending")
            )
            pending_orders = result.scalars().all()

            # 强制时区处理，解决本地和生产环境差异
            active_pending_count = 0
            for order in pending_orders:
                try:
                    # 强制确保时区一致性
                    if hasattr(order.expires_at, 'tzinfo') and order.expires_at.tzinfo is None:
                        # 无时区信息，假设为UTC
                        order_expires = order.expires_at.replace(tzinfo=timezone.utc)
                    else:
                        # 有时区信息或其他情况，直接使用
                        order_expires = order.expires_at

                    if order_expires > current_time:
                        active_pending_count += 1
                except Exception as time_error:
                    logger.warning(f"订单 {order.order_id[:8]} 时间处理异常: {time_error}")
                    # 出错时保守处理，认为订单仍活跃
                    active_pending_count += 1

            # 日志去重：只有状态变化时才打印
            if (len(pending_orders) != self.last_log_state['pending_count'] or
                active_pending_count != self.last_log_state['active_pending_count']):
                log_message = f"订单统计变化: 总pending={len(pending_orders)}, 未过期pending={active_pending_count}"
                if pending_orders or active_pending_count:
                    logger.info(log_message)
                else:
                    logger.debug(log_message)
                self.last_log_state['pending_count'] = len(pending_orders)
                self.last_log_state['active_pending_count'] = active_pending_count

            # 这样过期订单才能被 expire_old_orders() 处理
            return len(pending_orders) > 0
        except Exception as e:
            # 只有错误变化时才打印，避免重复日志
            error_str = str(e)
            if self.last_log_state['last_error'] != error_str:
                logger.exception(f"检查运行条件失败: {e}")
                self.last_log_state['last_error'] = error_str
            return True  # 出错时继续运行
    
    async def trigger_check_after_delay(self, delay_seconds: int = 20):
        """订单创建后延迟触发检查（由subscribe接口调用）"""
        try:
            trigger_time = time.time() + delay_seconds
            
            # 检查是否已有更早的触发时间
            existing_trigger = await redis_client.get(self.redis_key_trigger)
            if existing_trigger:
                existing_time = float(self._redis_value_to_str(existing_trigger))
                if existing_time <= trigger_time:
                    logger.debug(f"已有更早的触发时间，保持原有触发: {existing_time}")
                    return
            
            # 设置新的触发时间
            await redis_client.setex(self.redis_key_trigger, 60, str(trigger_time))
            logger.info(f"支付检查器将在 {delay_seconds}秒后启动检查")
            
        except Exception as e:
            logger.exception(f"设置触发时间失败: {e}")

    async def run_service(self):
        """运行支付检查服务主循环 - 智能触发版"""
        
        try:
            await redis_client.setex(self.redis_key_service_running, 3600, "true")
            
            # 初始检查：后端启动时只检查一次数据库
            db = AsyncSessionLocal()
            try:
                has_pending = await self.should_continue_running(db)
                if has_pending:
                    logger.info("发现待处理会员订单，立即开始检查循环")
                else:
                    logger.debug("无待处理会员订单，进入触发等待模式")
            finally:
                try:
                    await db.commit()
                except:
                    await db.rollback()
                finally:
                    await db.close()

            while True:
                start_time = time.time()
                db = AsyncSessionLocal()
                db_closed = False  # 标记数据库是否已关闭
                
                try:
                    # 检查是否有待处理订单
                    if not await self.should_continue_running(db):
                        # 没有订单时，先关闭数据库连接再等待触发
                        try:
                            await db.commit()
                        except:
                            await db.rollback()
                        finally:
                            await db.close()
                            db_closed = True

                        await self._wait_for_trigger()
                        continue

                    # 运行检查周期 - 使用同一个数据库连接
                    stats = await self.run_single_check_cycle(db)

                    # 等待下次检查
                    elapsed = time.time() - start_time
                    sleep_time = max(0, self.check_interval - elapsed)
                    if sleep_time > 0:
                        await asyncio.sleep(sleep_time)

                except Exception as e:
                    logger.exception(f"检查周期异常: {e}")
                    try:
                        await db.rollback()
                    except:
                        pass
                    await asyncio.sleep(5)
                finally:
                    if not db_closed:
                        try:
                            await db.commit()
                        except:
                            await db.rollback()
                        finally:
                            await db.close()
                    
        except KeyboardInterrupt:
            logger.info("服务手动停止")
        except Exception as e:
            logger.exception(f"服务异常: {e}")
        finally:
            try:
                await redis_client.delete(self.redis_key_service_running)
                logger.info("支付检查服务已停止")
            except:
                pass

    async def _wait_for_trigger(self):
        """等待触发信号或超时"""
        while True:
            try:
                trigger_data = await redis_client.get(self.redis_key_trigger)
                if trigger_data:
                    trigger_time = float(self._redis_value_to_str(trigger_data))
                    current_time = time.time()

                    if current_time >= trigger_time:
                        await redis_client.delete(self.redis_key_trigger)
                        logger.info("触发时间已到，开始支付检查")
                        return
                    else:
                        wait_time = min(trigger_time - current_time, 30)
                        await asyncio.sleep(wait_time)
                        continue  # 触发时间未到，重新检查 Redis（可能已被更新）
                await asyncio.sleep(30)
            except Exception as e:
                logger.exception(f"等待触发信号失败: {e}")
                await asyncio.sleep(30)

# 全局实例（延迟初始化，线程安全）
_payment_checker_lock = asyncio.Lock()
payment_checker_final: Optional[PremiumPaymentCheckerFinal] = None

async def get_payment_checker() -> PremiumPaymentCheckerFinal:
    """获取全局实例，确保已初始化。多协程并发调用时互斥初始化。"""
    global payment_checker_final
    if payment_checker_final is not None:
        return payment_checker_final
    async with _payment_checker_lock:
        if payment_checker_final is None:
            payment_checker_final = PremiumPaymentCheckerFinal()
            await payment_checker_final.initialize()
        return payment_checker_final

async def run_payment_service():
    """启动支付检查服务"""
    checker = await get_payment_checker()
    await checker.run_service()

if __name__ == "__main__":
    asyncio.run(run_payment_service())
