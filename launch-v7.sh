#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
[ -x .venv/bin/python ] || bash setup.sh
echo "Checking PeakCut V7..."
grep -q 'V7 · CAPTION FIX' index.html
grep -q 'm.transcribe(samples' peakcut.py
.venv/bin/python -m py_compile server.py peakcut.py
command -v ffmpeg >/dev/null
command -v ffprobe >/dev/null
echo "Testing real Whisper PCM transcription with a one-second silent sample (tiny model may download on first use)..."
.venv/bin/python - <<'PYCODE'
import tempfile, pathlib, wave
from peakcut import transcribe
with tempfile.TemporaryDirectory() as d:
    p=pathlib.Path(d)/"test.wav"
    with wave.open(str(p),"wb") as f:
        f.setparams((1,2,16000,0,"NONE","not compressed"))
        f.writeframes(b"\x00\x00"*16000)
    result=transcribe(p,"tiny","en")
    assert isinstance(result,list)
print("V7 CAPTION TEST PASSED",flush=True)
PYCODE
echo "Starting V7 on port 8769. Keep this terminal open and use the full private HTTPS link below."
exec .venv/bin/python -u server.py --lan --port 8769
