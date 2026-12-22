"""What every page gets: state, services and the command sink."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from core import dialing
from core.services.contacts import ContactService
from core.state import AppState


@dataclass
class ShellContext:
    state: AppState
    contacts: ContactService
    cfg: object
    dial: Callable[[str], None]          # place a call
    command: Callable[..., None]         # generic command: command(name, *args)
    suggestions: object = None           # core.services.suggest.SuggestionIndex
    audio_devices: object = None         # core.services.audio_devices.DeviceWatcher
    intelligence: object = None          # intelligence.engine.IntelligenceEngine (optional)
    call_levels: Callable[[], tuple] = None   # () -> (speaker, mic) levels 0..1 during a call
    updates: object = None               # core.services.update_check.UpdateCheck

    def fmt(self, number: str) -> str:
        return dialing.format_for_display(number, self.state.region) if number else ""
