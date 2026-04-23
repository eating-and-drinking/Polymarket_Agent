"""Follower websocket compatibility patch tests."""

import sys
from pathlib import Path
from unittest.mock import MagicMock

from websockets.asyncio.connection import Connection
from websockets.protocol import CLOSED

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))

from backend.follower.core.websocket_compat import apply_websocket_connection_lost_patch


class TestWebsocketCompat:
    def test_apply_websocket_connection_lost_patch_is_idempotent(self):
        original = Connection.connection_lost
        try:
            apply_websocket_connection_lost_patch()
            patched = Connection.connection_lost
            apply_websocket_connection_lost_patch()

            assert Connection.connection_lost is patched
            assert Connection.connection_lost is not original
        finally:
            Connection.connection_lost = original

    def test_patched_connection_lost_tolerates_missing_recv_messages(self):
        original = Connection.connection_lost
        try:
            apply_websocket_connection_lost_patch()

            conn = object.__new__(Connection)
            exc = ConnectionResetError()
            conn.protocol = MagicMock()
            conn.protocol.state = CLOSED
            conn.set_recv_exc = MagicMock()
            conn.abort_pings = MagicMock()
            conn.keepalive_task = MagicMock()
            conn.connection_lost_waiter = MagicMock()
            conn.paused = True
            drain_waiter = MagicMock()
            drain_waiter.done.return_value = False
            conn.drain_waiters = [drain_waiter]

            Connection.connection_lost(conn, exc)

            conn.protocol.receive_eof.assert_called_once()
            conn.set_recv_exc.assert_called_once_with(exc)
            conn.abort_pings.assert_called_once_with()
            conn.keepalive_task.cancel.assert_called_once_with()
            conn.connection_lost_waiter.set_result.assert_called_once_with(None)
            assert conn.paused is False
            drain_waiter.set_exception.assert_called_once_with(exc)
        finally:
            Connection.connection_lost = original
