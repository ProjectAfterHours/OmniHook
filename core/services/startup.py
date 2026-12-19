"""
Run heavy start-up work once the phone has connected.

Connecting the phone is a timed handshake: if HandsFree is busy loading
something big (Google's Messages page, the speech model) right then, the
phone can give up and drop the call link. So heavier work waits until the
phone is connected, plus a moment, or until it's clear no phone is coming.
"""
from __future__ import annotations

import logging
from typing import Callable

from PyQt6.QtCore import QObject, QTimer

logger = logging.getLogger(__name__)

SETTLE_MS = 3000          # after the phone connects
FALLBACK_MS = 30000       # no phone connected by then: go ahead anyway


def after_phone_connects(state, fn: Callable[[], None], parent: QObject,
                         settle_ms: int = SETTLE_MS, fallback_ms: int = FALLBACK_MS,
                         name: str = "") -> None:
    """Call fn once: settle_ms after the phone is connected (now or later),
    or after fallback_ms if it never connects."""
    from core.state import Connection
    done = {"v": False}

    def run():
        if done["v"]:
            return
        done["v"] = True
        try:
            state.changed.disconnect(on_change)
        except TypeError:
            pass
        from PyQt6 import sip
        if sip.isdeleted(parent):
            return
        if name:
            logger.debug("Start-up: %s", name)
        try:
            fn()
        except RuntimeError as e:          # its window or engine was closed meanwhile
            logger.debug("Start-up: %s skipped (%s)", name or fn, e)

    def later(ms):
        t = QTimer(parent)                 # stops with its owner
        t.setSingleShot(True)
        t.timeout.connect(run)
        t.timeout.connect(t.deleteLater)
        t.start(ms)

    def on_change(field):
        if field == "connection" and state.connection == Connection.CONNECTED:
            later(settle_ms)

    state.changed.connect(on_change)
    if state.connection == Connection.CONNECTED:
        later(settle_ms)
    later(fallback_ms)
