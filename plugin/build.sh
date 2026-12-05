#!/bin/sh
# Compila el plugin con mingw (desde Linux). Necesita el SCS Telemetry SDK 1.14 (https://modding.scssoft.com/wiki/Documentation/Engine/SDK/Telemetry)
# descomprimido en ./sdk (carpeta con include/). Copiar el .dll a <juego>/bin/win_x64/plugins/
set -e
cd "$(dirname "$0")"
SDK=${SDK:-sdk}
x86_64-w64-mingw32-g++ -O2 -shared -static -std=c++17 -I"$SDK/include" copilot_telemetry.cpp -o copilot_telemetry.dll -lws2_32
echo "ok: $(pwd)/copilot_telemetry.dll"
