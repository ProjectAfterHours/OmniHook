"""
Extension points for the Local Call Intelligence Engine (separate spec).

OmniHook itself has no speech recognition. The intelligence engine, when it
exists, registers providers here; the interface shows the matching controls
only while a provider is registered *and* reports itself available. With
nothing registered, no voice button and no empty in-call panels appear.

    from core import intelligence
    intelligence.registry.set_voice_provider(MyVoiceDialer())
    intelligence.registry.add_call_panel(CallPanel("ivr", "Smart IVR", factory))

Voice dialling never places a call by itself: a recognised request only fills
the number entry and asks the user to confirm (DialIntent.needs_confirmation).
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Callable, Optional, Protocol



class VoiceState(str, Enum):
    READY = "ready"
    STARTING = "starting"              # opening the microphone / loading the model
    LISTENING = "listening"
    PROCESSING = "processing"
    CONFIRM = "confirm"                # a number/contact was recognised
    CHOOSE_CONTACT = "choose_contact"  # several contacts matched
    FAILED = "failed"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True)
class DialIntent:
    number: str = ""
    contact_id: Optional[int] = None
    candidates: tuple = ()             # contact ids when the choice is ambiguous
    transcript: str = ""
    needs_confirmation: bool = True    # always True for voice
    query: str = ""                    # spoken name to show when choosing a contact
    label: str = ""                    # number type chosen (Mobile, Work…)
    note: str = ""                     # e.g. "No work number; using Mobile"


class VoiceDialProvider(Protocol):
    """What the intelligence engine implements for voice dialling.

    It must be a QObject with signals state_changed(VoiceState) and
    intent(DialIntent).
    """
    def available(self) -> bool: ...
    def start(self) -> None: ...
    def cancel(self) -> None: ...


@dataclass
class CallPanel:
    """An in-call panel (Smart IVR, live captions, Hold for Me, …)."""
    key: str
    title: str
    factory: Callable[..., object]           # factory(ctx) -> QWidget
    available: Callable[[], bool] = lambda: True
    icon: str = "sparkle"


class _Signal:
    """Tiny Qt-free signal: widgets connect; dead receivers are dropped."""

    def __init__(self):
        self._slots: list = []            # weak references: a listener can go away

    @staticmethod
    def _ref(slot):
        import weakref
        if hasattr(slot, "__self__") and hasattr(slot, "__func__"):
            return weakref.WeakMethod(slot)
        return lambda: slot              # plain functions are kept

    def connect(self, slot):
        self._slots.append(self._ref(slot))

    def disconnect(self, slot):
        self._slots = [r for r in self._slots if r() is not None and r() != slot]

    @staticmethod
    def _gone(slot) -> bool:
        """The Qt object behind a bound method was deleted. Calling into it
        raises on some PyQt6 versions and crashes on others (6.10)."""
        owner = getattr(slot, "__self__", None)
        if owner is None:
            return False
        try:
            from PyQt6 import sip
            return sip.isdeleted(owner)
        except (ImportError, TypeError):
            return False

    def emit(self):
        for ref in list(self._slots):
            slot = ref()
            if slot is None or self._gone(slot):
                self._slots = [r for r in self._slots if r is not ref]
                continue
            try:
                slot()
            except RuntimeError:          # the widget behind the slot was deleted
                self._slots = [r for r in self._slots if r is not ref]


class IntelligenceRegistry:
    """Where the intelligence engine registers features. Plain Python so it can
    exist before (and without) a Qt application."""

    def __init__(self):
        self.changed = _Signal()
        self._voice: Optional[object] = None
        self._panels: list[CallPanel] = []

    # voice dialling
    def set_voice_provider(self, provider) -> None:
        self._voice = provider
        self.changed.emit()

    def voice_provider(self):
        v = self._voice
        try:
            return v if v is not None and v.available() else None
        except Exception:
            return None

    # in-call panels
    def add_call_panel(self, panel: CallPanel) -> None:
        self._panels = [p for p in self._panels if p.key != panel.key] + [panel]
        self.changed.emit()

    def remove_call_panel(self, key: str) -> None:
        self._panels = [p for p in self._panels if p.key != key]
        self.changed.emit()

    def call_panels(self) -> list[CallPanel]:
        out = []
        for p in self._panels:
            try:
                if p.available():
                    out.append(p)
            except Exception:
                pass
        return out

    def clear(self) -> None:
        self._voice = None
        self._panels = []
        self.changed.emit()


registry = IntelligenceRegistry()
