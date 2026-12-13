"""Prepare six fixed, local voice samples. No user text or quota is involved."""
import sys,wave
from pathlib import Path
import numpy as np
from kokoro_onnx import Kokoro
from voiceover import VOICES

def main():
    models=Path(sys.argv[1]).resolve()
    out=models/'previews-v1'
    out.mkdir(mode=0o700,exist_ok=True)
    missing=[voice for voice in VOICES if not (out/(voice+'.wav')).is_file()]
    if not missing:
        print('All six voice previews are ready.')
        return
    tts=Kokoro(str(models/'kokoro-v1.0.int8.onnx'),str(models/'voices-v1.0.bin'))
    for voice in missing:
        samples,rate=tts.create('Hello! This is how my voice sounds. Welcome to PeakCut Studio.',voice=voice,speed=1.0,lang=VOICES[voice])
        samples=np.asarray(samples,dtype=np.float32).reshape(-1)
        if not len(samples) or not np.isfinite(samples).all(): raise RuntimeError('Invalid voice sample.')
        pcm=(np.clip(samples,-1,1)*32767).astype('<i2')
        pending=out/(voice+'.tmp')
        with wave.open(str(pending),'wb') as wav:
            wav.setparams((1,2,int(rate),0,'NONE','not compressed'))
            wav.writeframes(pcm.tobytes())
        pending.replace(out/(voice+'.wav'))
        print('Voice sample ready:',voice,flush=True)
if __name__=='__main__': main()
