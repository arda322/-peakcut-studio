#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
PY="$PWD/.venv/bin/python"
test -x "$PY" || { echo "REPAIR FAILED: original Python environment missing"; exit 1; }
echo "Updating the original project and V4 copies..."
for d in /workspaces/-peakcut-studio /workspaces/peakcut-v4-*; do
  if [ -d "$d/.git" ]; then
    git -C "$d" pull --ff-only origin main
    grep -q 'm.transcribe(samples' "$d/peakcut.py" || { echo "REPAIR FAILED: outdated code in $d"; exit 1; }
    echo "Updated: $d"
  fi
done
echo "Checking the actual Whisper audio decoder..."
check_audio() {
"$PY" - <<'PYCODE'
import av, tempfile, wave, pathlib
from faster_whisper.audio import decode_audio
from importlib.metadata import version
print("Whisper:", version("faster-whisper"), "PyAV:", av.__version__)
with tempfile.TemporaryDirectory() as tmp:
    p = pathlib.Path(tmp) / "test.wav"
    with wave.open(str(p), "wb") as w:
        w.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        w.writeframes(b"\x00\x00" * 16000)
    samples = decode_audio(str(p))
    assert len(samples) == 16000, "Unexpected decoded audio length"
print("AUDIO DECODER TEST PASSED")
PYCODE
}
if ! check_audio; then
    "$PY" -m pip install --force-reinstall --no-deps "av==18.1.0"
    check_audio
fi
echo "REPAIR PASSED: corrected scripts present and Whisper audio decoding works."
echo "Return to your existing PeakCut tab and submit a new job. If it fails, send the processing log (not your private access key)."
