"""Local call intelligence: offline voice dialing and Smart IVR.

Everything runs on this computer. No audio, transcripts or recordings are
stored or sent anywhere unless the user turns on saving in Settings.

    models.py      speech model install / remove / status (Vosk)
    recognizer.py  Recognizer interface + Vosk implementation
    mic.py         push-to-talk microphone capture (bounded, non-blocking)
    numbers.py     spoken numbers → digits ("double five", "plus forty-four")
    intents.py     transcript → dial intent (contact or number)
    voice_dial.py  VoiceDialProvider for core.intelligence.registry
    tap.py         non-blocking PCM tap on decoded call audio
    ivr.py         deterministic phone-menu parsing
    ivr_store.py   local SQLite knowledge of menus per number
"""
