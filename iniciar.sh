#!/usr/bin/env bash
# Copiloto de voz para ATS/ETS2. Uso: ./iniciar.sh [--simular] [--seco]      Parar: Ctrl+C
# LLM: Grok (xAI) por defecto con XAI_API_KEY en .env; o cualquier servidor compatible con OpenAI en LLM_URL.
cd "$(dirname "$0")"; mkdir -p logs
[ -f .env ] && { set -a; . ./.env; set +a; }
# voz a las gafas si están conectadas a WiVRn (si no, a la salida por defecto)
if command -v pactl >/dev/null && pactl list short sinks | grep -q wivrn.sink; then export PULSE_SINK=wivrn.sink; echo "voz -> gafas (wivrn.sink)"; fi
exec python3 copiloto.py "$@"
