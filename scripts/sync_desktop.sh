#!/usr/bin/env bash
# Install the same frozen-app dependencies locally and in Actions.
set -euo pipefail
cd "$(dirname "$0")/.."

args=(--locked --group desktop-build --extra all --extra smart-turn)
if [[ "$OSTYPE" == darwin* ]]; then
    # Rebuild WebRTC for the DMG's minimum OS. The local cache can contain
    # a library built for a newer developer machine.
    export MACOSX_DEPLOYMENT_TARGET=26.0
    args+=(--no-cache --reinstall-package aec-audio-processing)
fi
uv sync "${args[@]}"
