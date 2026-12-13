#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
umask 077
mkdir -p jobs/voice-models
python3 -m venv jobs/voice-runtime
jobs/voice-runtime/bin/python -m pip install kokoro-onnx
if ! command -v espeak-ng >/dev/null; then
  sudo apt-get update
  sudo apt-get install -y espeak-ng
fi
base=https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.1
for file in kokoro-v1.0.int8.onnx voices-v1.0.bin; do
  if [ ! -s "jobs/voice-models/$file" ]; then
    curl --fail --location --retry 2 --max-time 600 "$base/$file" -o "jobs/voice-models/$file.tmp"
    mv "jobs/voice-models/$file.tmp" "jobs/voice-models/$file"
  fi
done
jobs/voice-runtime/bin/python -m py_compile voiceover.py
jobs/voice-runtime/bin/python -c 'from kokoro_onnx import Kokoro; print("AI voice engine installed")'
jobs/voice-runtime/bin/python voice-preview.py jobs/voice-models
echo "Voice setup complete. Start PeakCut with bash launch.sh --restart."
