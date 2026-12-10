#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
echo "PeakCut Stable repair starting..."
if [ ! -x .venv/bin/python ] || ! command -v ffmpeg >/dev/null || ! command -v ffprobe >/dev/null; then
    bash setup.sh
fi
PY=.venv/bin/python
check() {
"$PY" - <<'PYCODE'
import av, numpy, cv2, faster_whisper, yt_dlp, wave, tempfile, pathlib
from importlib.metadata import version
from faster_whisper.audio import decode_audio
assert version("faster-whisper") == "1.2.1", "Whisper version must be 1.2.1"
assert av.__version__ == "18.0.0", "PyAV version must be 18.0.0"
with tempfile.TemporaryDirectory() as d:
    p=pathlib.Path(d)/"sample.wav"
    with wave.open(str(p),"wb") as f:
        f.setparams((1,2,16000,0,"NONE","not compressed"))
        f.writeframes(b"\x00\x00"*16000)
    assert len(decode_audio(str(p)))==16000
print("CAPTION AUDIO DECODER PASSED")
PYCODE
}
if ! check; then
    "$PY" -m pip install -r requirements.txt
    check
fi
"$PY" -m py_compile peakcut.py server.py accounts.py social_auth.py
grep -q 'm.transcribe(samples' peakcut.py
grep -q 'stable-1' server.py
echo "Starting website. Whisper model downloads only when you request captions."
bash launch.sh --restart
