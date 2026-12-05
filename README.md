# Truck Copilot: a voice co-driver for American / Euro Truck Simulator

A talking co-driver that rides with you in **American Truck Simulator** and **Euro Truck Simulator 2**. She reads the game's
telemetry, reacts to what happens on the road (a new delivery, a fine, low fuel, time to sleep, the song that just started)
and chats with you **by voice**. She is good company, **not a driving instructor**: she never lectures about speed or rules.

```
game ── plugin (C++, SCS SDK) ── UDP JSON 2 Hz ──► copiloto.py ── triggers + per-topic cooldowns ──► LLM ──► edge-tts ──► speakers / VR headset
                                                      ▲                                                           └──► :8841/level (mouth level for an avatar/overlay)
your microphone ── escucha.py (Whisper on CPU) ───────┘  POST /evento
```

## Pieces
- **`plugin/copilot_telemetry.cpp`:** a telemetry plugin for the SCS SDK. It sends speed, navigation, fuel, wear, rest time,
  job and truck data, plus gameplay events (`job.delivered`, `player.fined`, ferry/train...), as JSON over UDP to `127.0.0.1:25560`.
  It is cross-compiled from Linux with mingw (`plugin/build.sh`) and works in both games, including under Proton.
- **`copiloto.py`:** the brain. Triggers have **per-topic cooldowns** (fine 20 min, fuel 40, rest 60...), plus a global cooldown
  and a random topic after a long silence. Any **OpenAI-compatible** LLM works (llama.cpp, LM Studio, Ollama, a cloud API).
  It keeps the recent conversation as context and discards refusals or replies in the wrong format.
  An optional **Japanese mode** speaks in Japanese and returns a Spanish subtitle.
- **`escucha.py`:** the ears. An energy-based voice detector with an adaptive noise floor feeds **faster-whisper on CPU**
  (no GPU needed). It doesn't listen while the copilot talks, so she never answers herself, and it filters common Whisper
  hallucinations. Defaults to the Meta Quest microphone through WiVRn (`--mic` for any other source).
- **HTTP:** `GET /level` returns the mouth level and current text (lip-sync and subtitles), `GET /telemetria` returns a clean
  JSON for overlays, `POST /evento` injects chat messages or new subscribers, and `GET /modo?ja=1` toggles the Japanese mode.

## Run
```bash
pip install -r requirements.txt
SDK=/path/to/scs_sdk ./plugin/build.sh          # then copy copilot_telemetry.dll to <game>/bin/win_x64/plugins/
LLM_URL=http://127.0.0.1:8080 ./iniciar.sh       # --simular = fake trip without the game, --seco = no LLM/voice
python escucha.py --mic <pipewire-source>        # optional: talk to her
```
Settings: `NOMBRE`, `VOZ` (an edge-tts voice), `LLM_URL`, `LLM_KEY`, `LLM_MODEL`, `SILENCIO`, `JA_PROB`. The persona is a
cyber cat-girl drummer who speaks neutral Latin-American Spanish; edit `PERSONA` in `copiloto.py` to make your own.

The SCS Telemetry SDK is not included: download it from SCS Software. Code comments are in Spanish.

---
Made by [alicetech-dev](https://github.com/alicetech-dev).
