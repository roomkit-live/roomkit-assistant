#!/usr/bin/env bash
# Build a distributable app with PyInstaller.
# Usage: bash scripts/build_app.sh
#
# Produces:
#   macOS  → dist/roomkit assistant.app  (signed + notarized if env vars set)
#   Linux  → dist/roomkit assistant/  (one-dir bundle)
#
# Environment variables (macOS code signing & notarization):
#   CODESIGN_IDENTITY  — e.g. "Developer ID Application: Your Name (TEAMID)"
#   APPLE_NOTARY_PROFILE — existing notarytool keychain profile instead of Apple credentials
#   APPLE_ID           — Apple ID email for notarization
#   APPLE_PASSWORD     — App-specific password for notarization
#   APPLE_TEAM_ID      — 10-char Apple Developer Team ID
set -euo pipefail

cd "$(dirname "$0")/.."

# `--extra all` is load-bearing: the base install is core-only, and a bare
# `uv sync` would bundle an app with no AI backend at all.  smart-turn is
# added on top (onnxruntime + transformers, no torch); it excludes qwen3-tts
# (conflicting transformers pins), which stays out with pocket-tts — the two
# pull GBs of torch.  transformers loads WhisperFeatureExtractor
# lazily, hence its modules among the hidden imports below.
echo "==> Installing dependencies..."
bash scripts/sync_desktop.sh
# Optional local build of the native providers before a wheel reaches PyPI.
if [[ -n "${ROOMKIT_PROVIDERS_WHEEL:-}" ]]; then
    uv pip install --python .venv/bin/python --no-deps "$ROOMKIT_PROVIDERS_WHEEL"
fi

# OS-specific separator for --add-data
SEP=":"
if [[ "$OSTYPE" == "msys" || "$OSTYPE" == "cygwin" || "$OSTYPE" == "win32" ]]; then
    SEP=";"
fi

EXTRA_ARGS=()
if [[ "$OSTYPE" == "darwin"* ]]; then
    EXTRA_ARGS+=(--windowed)
    if [[ -n "${CODESIGN_IDENTITY:-}" ]]; then
        EXTRA_ARGS+=(--codesign-identity "$CODESIGN_IDENTITY" --osx-entitlements-file entitlements.plist)
    fi
    [[ -f assets/icon.icns ]] && EXTRA_ARGS+=(--icon=assets/icon.icns)
elif [[ "$OSTYPE" == "linux"* ]]; then
    [[ -f assets/icon.png ]] && EXTRA_ARGS+=(--icon=assets/icon.png)
fi

echo "==> Collecting third-party notices..."
uv run --no-sync python scripts/write_notices.py

echo "==> Running PyInstaller..."
# The same flags as both build steps of .github/workflows/build.yml — the
# release builds; tests/test_build_flags.py fails when they drift.
uv run --no-sync pyinstaller \
    --name "roomkit assistant" \
    --noconfirm \
    --clean \
    "${EXTRA_ARGS[@]}" \
    --collect-submodules=roomkit \
    --collect-submodules=roomkit_assistant \
    --copy-metadata=roomkit-assistant \
    --copy-metadata=roomkit \
    --hidden-import=google.genai \
    --hidden-import=google.genai.live \
    --hidden-import=openai \
    --hidden-import=anthropic \
    --hidden-import=deepgram \
    --hidden-import=elevenlabs \
    --hidden-import=gradium \
    --hidden-import=ptts \
    --hidden-import=roomkit_providers.stt.mlx_audio \
    --hidden-import=roomkit_providers.llm.uzu \
    --hidden-import=roomkit_providers.tts.phonon \
    --hidden-import=roomkit_providers.pipeline.wake.tinyasr \
    --hidden-import=roomkit_providers.realtime.gemini \
    --hidden-import=roomkit_providers.realtime.fish_audio \
    --hidden-import=ptts._ptts \
    --hidden-import=websockets \
    --hidden-import=tiktoken_ext \
    --hidden-import=tiktoken_ext.openai_public \
    --hidden-import=sounddevice \
    --hidden-import=_sounddevice_data \
    --hidden-import=certifi \
    --hidden-import=aec_audio_processing \
    --collect-binaries=aec_audio_processing \
    --collect-binaries=sherpa_onnx \
    --hidden-import=sherpa_onnx \
    --collect-binaries=onnxruntime \
    --hidden-import=onnxruntime \
    --hidden-import=onnxruntime.capi._pybind_state \
    --hidden-import=transformers.models.whisper.feature_extraction_whisper \
    --hidden-import=transformers.feature_extraction_sequence_utils \
    --hidden-import=transformers.audio_utils \
    --hidden-import=pynput \
    --hidden-import=pynput.keyboard \
    --hidden-import=pynput.keyboard._darwin \
    --add-data "src/roomkit_assistant${SEP}roomkit_assistant" \
    src/roomkit_assistant/__main__.py
uv run --no-sync python scripts/check_bundled_keyring.py

if [[ "$OSTYPE" == "darwin"* ]]; then
    bash scripts/package_macos.sh
fi

echo "==> Build complete: dist/roomkit assistant"
