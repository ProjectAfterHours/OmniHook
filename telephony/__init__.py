"""Multi-call management on top of Bluetooth HFP.

The phone is the source of truth: calls are rebuilt from its AT+CLCC call
list after every relevant event, and only operations the phone advertises
(AT+CHLD=?) are offered. Nothing here touches the SCO audio path.

    model.py         CallSession, CallStatus, +CLCC parsing
    registry.py      stable sessions reconciled from CLCC snapshots
    capabilities.py  what the phone supports and what can be done right now
    manager.py       CallManager: queries, operations, AppState publishing
"""
