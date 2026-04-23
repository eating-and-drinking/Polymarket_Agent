"""日志配置模块"""
import asyncio
import logging
import os
import sys
import time
from datetime import timezone, timedelta
from pathlib import Path
import traceback
from loguru import logger

from app.core.config import settings

_TZ_CST = timezone(timedelta(hours=8))
_LOG_DIR = Path("logs")
_LOG_DIR.mkdir(parents=True, exist_ok=True)
Path(settings.LOG_FILE_PATH).parent.mkdir(parents=True, exist_ok=True)

# 防抖：记录每个错误 key 的上次发送时间
_alert_last_sent: dict = {}


def _format_log_message(message, args):
    """兼容 logging 风格的 %s 占位和 Loguru 常规字符串消息。"""
    if not args:
        return message

    if not isinstance(message, str):
        message = str(message)

    try:
        if "%" in message and "{" not in message:
            return message % args
    except Exception:
        pass

    try:
        return message.format(*args)
    except Exception:
        return " ".join([message, *[str(arg) for arg in args]])


def _normalize_exception(exc_info):
    """将 logging 风格的 exc_info 转为 Loguru 可识别的 exception 参数。"""
    if not exc_info:
        return None
    if exc_info is True:
        current = sys.exc_info()
        return current if current[0] is not None else None
    if isinstance(exc_info, BaseException):
        return (type(exc_info), exc_info, exc_info.__traceback__)
    if isinstance(exc_info, tuple) and len(exc_info) == 3:
        return exc_info
    return None


class CompatibleLogger:
    """兼容标准 logging 用法的 Loguru 包装器。"""

    def __init__(self, base_logger):
        self._logger = base_logger

    def _log(self, level: str, message, *args, **kwargs):
        exc_info = kwargs.pop("exc_info", None)
        exception = kwargs.pop("exception", None)
        depth = kwargs.pop("depth", 2)

        normalized_exception = _normalize_exception(exception) or _normalize_exception(exc_info)
        formatted_message = _format_log_message(message, args)

        self._logger.opt(depth=depth, exception=normalized_exception).log(
            level.upper(),
            formatted_message,
            **kwargs,
        )

    def debug(self, message, *args, **kwargs):
        self._log("DEBUG", message, *args, **kwargs)

    def info(self, message, *args, **kwargs):
        self._log("INFO", message, *args, **kwargs)

    def warning(self, message, *args, **kwargs):
        self._log("WARNING", message, *args, **kwargs)

    def error(self, message, *args, **kwargs):
        self._log("ERROR", message, *args, **kwargs)

    def critical(self, message, *args, **kwargs):
        self._log("CRITICAL", message, *args, **kwargs)

    def success(self, message, *args, **kwargs):
        self._log("SUCCESS", message, *args, **kwargs)

    def exception(self, message, *args, **kwargs):
        kwargs.setdefault("exc_info", True)
        self._log("ERROR", message, *args, **kwargs)

    def __getattr__(self, item):
        return getattr(self._logger, item)


def _should_send_alert(key: str) -> bool:
    """防抖检查，同一 key 在冷却期内只发一次"""
    now = time.time()
    last = _alert_last_sent.get(key, 0)
    if now - last >= settings.ALERT_COOLDOWN_SECONDS:
        _alert_last_sent[key] = now
        return True
    return False


def _make_alert_sink():
    """创建错误报警 sink（同步包装异步发送）"""

    def sink(message):
        if not settings.ALERT_EMAIL or not settings.EMAIL_ENABLED:
            return

        record = message.record
        msg = record["message"]

        # 业务预期错误，不触发报警（API key 无效、权限不足等用户侧问题）
        _SKIP_CODES = {"-2015", "-2014", "-1003", "-1021"}
        if any(code in msg for code in _SKIP_CODES):
            return

        # 用 name:function:line 作为防抖 key
        key = f"{record['name']}:{record['function']}:{record['line']}"
        if not _should_send_alert(key):
            return

        exc_text = ""
        if record.get("exception") and record["exception"][0] is not None:
            exc_text = "".join(traceback.format_exception(*record["exception"]))

        # 转东八区时间
        cst_time = record["time"].astimezone(_TZ_CST)
        time_str = cst_time.strftime("%Y-%m-%d %H:%M:%S CST+8")
        location = f"{record['name']}:{record['function']}:{record['line']}"
        msg_text = record["message"]

        subject = f"[ERROR] Folus | {record['name']}"

        # 纯文本
        body = f"时间: {time_str}\n模块: {location}\n\n错误信息:\n{msg_text}\n"
        if exc_text:
            body += f"\n异常堆栈:\n{exc_text}"

        # HTML
        exc_html = (
            f'<div style="margin-top:16px"><div style="font-size:13px;color:#666;margin-bottom:6px">异常堆栈</div>'
            f'<pre style="background:#1e1e1e;color:#ff6b6b;padding:16px;border-radius:6px;font-size:12px;'
            f'overflow-x:auto;white-space:pre-wrap;word-break:break-all">{exc_text}</pre></div>'
        ) if exc_text else ""

        html = f"""<html><body style="margin:0;padding:0;background:#f4f4f4;font-family:Arial,sans-serif">
<div style="max-width:700px;margin:30px auto;background:#fff;border-radius:8px;overflow:hidden;box-shadow:0 2px 8px rgba(0,0,0,.1)">
  <div style="background:#d32f2f;padding:20px 24px">
    <h2 style="margin:0;color:#fff;font-size:18px">🚨 ERROR 报警 — Folus</h2>
  </div>
  <div style="padding:24px">
    <table style="width:100%;border-collapse:collapse;margin-bottom:20px">
      <tr><td style="padding:8px 12px;background:#fafafa;border:1px solid #eee;width:80px;color:#666;font-size:13px">时间</td>
          <td style="padding:8px 12px;border:1px solid #eee;font-size:13px">{time_str}</td></tr>
      <tr><td style="padding:8px 12px;background:#fafafa;border:1px solid #eee;color:#666;font-size:13px">级别</td>
          <td style="padding:8px 12px;border:1px solid #eee"><span style="background:#d32f2f;color:#fff;padding:2px 8px;border-radius:3px;font-size:12px">ERROR</span></td></tr>
      <tr><td style="padding:8px 12px;background:#fafafa;border:1px solid #eee;color:#666;font-size:13px">模块</td>
          <td style="padding:8px 12px;border:1px solid #eee;font-size:13px;font-family:monospace;word-break:break-all;overflow-wrap:anywhere">{location}</td></tr>
    </table>
    <div style="font-size:13px;color:#666;margin-bottom:6px">错误信息</div>
    <pre style="background:#fff8e1;border-left:4px solid #ffc107;padding:12px 16px;margin:0 0 0 0;font-size:13px;white-space:pre-wrap;word-break:break-all;border-radius:0 4px 4px 0">{msg_text}</pre>
    {exc_html}
  </div>
  <div style="padding:12px 24px;background:#fafafa;border-top:1px solid #eee;font-size:12px;color:#999">
    此邮件由 Folus 自动发送，冷却时间 {settings.ALERT_COOLDOWN_SECONDS} 秒
  </div>
</div>
</body></html>"""

        # 在事件循环中异步发送（支持多邮箱，逗号分隔）
        async def _send():
            try:
                from app.services.email.smtp import SMTPEmailSender
                sender = SMTPEmailSender()
                recipients = [e.strip() for e in settings.ALERT_EMAIL.split(",") if e.strip()]
                for recipient in recipients:
                    await sender.send_email(recipient, subject, body, html)
            except Exception as e:
                print(f"[ALERT] 报警邮件发送失败: {e}", file=sys.stderr)

        try:
            loop = asyncio.get_event_loop()
            if loop.is_running():
                asyncio.ensure_future(_send())
            else:
                loop.run_until_complete(_send())
        except Exception:
            pass

    return sink


def setup_logger(name: str = None):
    """设置日志配置"""

    # 移除默认处理器
    logger.remove()

    # 控制台输出
    logger.add(
        sys.stdout,
        format="<green>{time:YYYY-MM-DD HH:mm:ss}</green> | <level>{level: <8}</level> | <cyan>{name}</cyan>:<cyan>{function}</cyan>:<cyan>{line}</cyan> - <level>{message}</level>",
        level=settings.LOG_LEVEL,
        colorize=True
    )

    # 文件输出
    logger.add(
        settings.LOG_FILE_PATH,
        format="{time:YYYY-MM-DD HH:mm:ss} | {level: <8} | {name}:{function}:{line} - {message}",
        level=settings.LOG_LEVEL,
        rotation=settings.LOG_MAX_SIZE,
        retention=f"{settings.LOG_BACKUP_COUNT} days",
        encoding="utf-8",
        enqueue=True  # 解决 Windows 多进程写入冲突
    )

    # 错误日志单独文件
    logger.add(
        "logs/error.log",
        format="{time:YYYY-MM-DD HH:mm:ss} | {level: <8} | {name}:{function}:{line} - {message}",
        level="ERROR",
        rotation="1 day",
        retention="7 days",
        encoding="utf-8"
    )

    # 错误报警邮件 sink
    logger.add(
        _make_alert_sink(),
        level="ERROR",
        format="{message}",
    )

    return CompatibleLogger(logger)


# 配置标准库日志（只输出到控制台，避免与 Loguru 文件冲突）
logging.basicConfig(
    level=getattr(logging, settings.LOG_LEVEL),
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout)
    ]
)
