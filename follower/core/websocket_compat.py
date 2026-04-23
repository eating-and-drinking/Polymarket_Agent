"""Follower websocket compatibility helpers."""

from websockets.asyncio.connection import Connection

_original_connection_lost = Connection.connection_lost


def _follower_safe_connection_lost(self, exc):
    if hasattr(self, "recv_messages"):
        return _original_connection_lost(self, exc)

    self.protocol.receive_eof()

    self.set_recv_exc(exc)
    self.abort_pings()

    if self.keepalive_task is not None:
        self.keepalive_task.cancel()

    self.connection_lost_waiter.set_result(None)

    if self.paused:
        self.paused = False
        for waiter in self.drain_waiters:
            if not waiter.done():
                if exc is None:
                    waiter.set_result(None)
                else:
                    waiter.set_exception(exc)


def apply_websocket_connection_lost_patch() -> None:
    """Patch websockets Connection.connection_lost for early disconnects."""
    if Connection.connection_lost is _follower_safe_connection_lost:
        return

    Connection.connection_lost = _follower_safe_connection_lost
