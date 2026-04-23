"""Core 模块"""

import sys

from . import logging as _logging
from . import redis as _redis
from . import settings as _settings
from . import websocket_compat as _websocket_compat
from .logging import setup_logging
from .redis import RedisSubscriber, close_redis, get_redis, init_redis, publish
from .settings import Settings, get_settings
from .websocket_compat import apply_websocket_connection_lost_patch

_package = sys.modules[__name__]
if __name__ == "backend.follower.core":
    sys.modules.setdefault("follower.core", _package)
    sys.modules.setdefault("follower.core.logging", _logging)
    sys.modules.setdefault("follower.core.redis", _redis)
    sys.modules.setdefault("follower.core.settings", _settings)
    sys.modules.setdefault("follower.core.websocket_compat", _websocket_compat)
elif __name__ == "follower.core":
    sys.modules.setdefault("backend.follower.core", _package)
    sys.modules.setdefault("backend.follower.core.logging", _logging)
    sys.modules.setdefault("backend.follower.core.redis", _redis)
    sys.modules.setdefault("backend.follower.core.settings", _settings)
    sys.modules.setdefault("backend.follower.core.websocket_compat", _websocket_compat)

__all__ = [
    "Settings",
    "get_settings",
    "init_redis",
    "close_redis",
    "get_redis",
    "publish",
    "RedisSubscriber",
    "setup_logging",
    "apply_websocket_connection_lost_patch",
]
