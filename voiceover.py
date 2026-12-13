"""Local, captioned 9:16 speech videos using preset Kokoro neural voices."""
import argparse,json,math,os,re,subprocess,sys,tempfile,textwrap,wave
from pathlib import Path
import numpy as np

VOICES={'af_heart':'en-us','af_sarah':'en-us','am_adam':'en-us','am_michael':'en-us','bf_emma':'en-gb','bm_george':'en-gb'}
DIMENSIONS={'144':(144,256),'240':(240,426),'360':(360,640),'480':(480,854),'720':(720,1280),'1080':(1080,1920),'1440':(1440,2560),'2160':(2160,3840)}
BACKGROUNDS={'dark':'0x111827','blue':'0x172554','purple':'0x31204A'}
FONTS=('DejaVu Sans','Arial','Verdana','Impact')

def phrases(text):
    group=[]
    for word in text.split():
        if group and (len(group)>=7 or len(' '.join(group+[word]))>38):
            yield ' '.join(group)
            group=[]
        group.append(word)
        if re.search(r'[.!?]$',word):
            yield ' '.join(group)
            group=[]
    if group: yield ' '.join(group)

def stamp(seconds):
    n=max(0,round(seconds*100))
    return f'{n//360000}:{n//6000%60:02}:{n//100%60:02}.{n%100:02}'

def caption_text(text):
    # Never interpret user script as ASS formatting instructions.
    text=text.replace('\\','＼').replace('{','｛').replace('}','｝')
    return r'\N'.join(textwrap.wrap(text,width=24,break_long_words=True))

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--request',required=True)
    ap.add_argument('--out',required=True)
    ap.add_argument('--models',required=True)
    args=ap.parse_args()
    data=json.loads(Path(args.request).read_text(encoding='utf-8'))
    text=data['text']; voice=data['voice']; speed=float(data['speed'])
    if not isinstance(text,str) or not 1<=len(text.strip())<=20000 or not 0.5<=speed<=2.0 or voice not in VOICES:
        raise ValueError('Invalid narration settings.')
    width,height=DIMENSIONS[data['quality']]
    background=BACKGROUNDS[data['background']]
    font=data['font']
    if font not in FONTS: raise ValueError('Invalid font.')
    from kokoro_onnx import Kokoro
    models=Path(args.models)
    print('Loading local AI voice model...',flush=True)
    tts=Kokoro(str(models/'kokoro-v1.0.int8.onnx'),str(models/'voices-v1.0.bin'))
    parts=list(phrases(text.strip()))
    out=Path(args.out).resolve()
    source=out/'source.video'
    media_options=['-protocol_whitelist','file,pipe','-format_whitelist','mov,matroska,webm,avi,mpegts,mpeg,flv,ogg']
    has_video=data.get('has_video',False)
    has_audio=False
    if has_video:
        if not source.is_file(): raise ValueError('Uploaded clip is missing.')
        info=json.loads(subprocess.run(['ffprobe','-v','error',*media_options,'-show_streams','-show_format','-of','json',str(source)],capture_output=True,text=True,check=True,timeout=30).stdout)
        duration=float(info['format']['duration'])
        if not math.isfinite(duration) or duration<0.2 or not any(t.get('codec_type')=='video' and not t.get('disposition',{}).get('attached_pic') for t in info['streams']): raise ValueError('Upload a valid video clip.')
        has_audio=any(t.get('codec_type')=='audio' for t in info['streams'])
    with tempfile.TemporaryDirectory(prefix='peakcut_voice_') as tmp:
        tmp=Path(tmp); rate=None; elapsed=0; segments=[]
        # Write each phrase to disk immediately rather than retaining a long script in RAM.
        with wave.open(str(tmp/'voice.wav'),'wb') as wav:
            for i,phrase in enumerate(parts):
                print(f'Generating narration {i+1}/{len(parts)}...',flush=True)
                samples,sr=tts.create(phrase,voice=voice,speed=speed,lang=VOICES[voice])
                samples=np.asarray(samples,dtype=np.float32).reshape(-1)
                if not len(samples) or not np.isfinite(samples).all(): raise RuntimeError('No valid speech generated.')
                if rate is None:
                    rate=int(sr)
                    wav.setparams((1,2,rate,0,'NONE','not compressed'))
                if int(sr)!=rate: raise RuntimeError('Unexpected voice sample rate.')
                silence_frames=round(rate*.12)
                start=elapsed; end=start+len(samples)/rate
                elapsed=end+silence_frames/rate
                if elapsed>1800:
                    print('Narration exceeds 30 minutes. Shorten your script or increase speaking speed.',flush=True)
                    raise SystemExit(1)
                segments.append({'start':start,'end':end,'text':phrase})
                pcm=(np.clip(samples,-1,1)*32767).astype('<i2')
                wav.writeframesraw(pcm.tobytes())
                wav.writeframesraw(bytes(silence_frames*2))
        size=max(10,round(height*.043)); edge=max(4,round(width*.07)); outline=max(1,round(height*.0025))
        header=f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 0
ScaledBorderAndShadow: yes
[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Main,{font},{size},&H00FFFFFF,&H00FFFFFF,&H00101010,&H80000000,-1,0,0,0,100,100,0,0,1,{outline},0,5,{edge},{edge},0,1
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
        events=[f"Dialogue: 0,{stamp(seg['start'])},{stamp(seg['end'])},Main,,0,0,0,,{caption_text(seg['text'])}" for seg in segments]
        (tmp/'captions.ass').write_text(header+'\n'.join(events)+'\n',encoding='utf-8-sig')
        print('Rendering 1/1: captioned voice video',flush=True)
        target=out/'clip_01.mp4'
        cmd=['ffmpeg','-hide_banner','-loglevel','error','-y']
        if has_video:
            cmd+=['-stream_loop','-1',*media_options,'-i',str(source)]
            filters=[f'fps=24,scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2',f'pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black','setsar=1']
        else:
            cmd+=['-f','lavfi','-i',f'color=c={background}:s={width}x{height}:r=24']; filters=[]
        cmd+=['-i','voice.wav']
        if data['captions']: filters.append('ass=captions.ass')
        cmd+=['-map','0:V:0' if has_video else '0:v:0']
        if has_video and has_audio and data.get('original_audio')=='quiet':
            cmd+=['-filter_complex','[0:a:0]volume=0.12[bg];[1:a:0][bg]amix=inputs=2:duration=first:normalize=0[a]','-map','[a]']
        else: cmd+=['-map','1:a:0']
        if filters: cmd+=['-vf',','.join(filters)]
        cmd+=['-t',str(elapsed),'-c:v','libx264','-threads','2','-preset','ultrafast','-crf','21','-pix_fmt','yuv420p','-c:a','aac','-b:a','128k','-movflags','+faststart',str(target)]
        subprocess.run(cmd,cwd=tmp,check=True,timeout=5400)
        report={'duration':elapsed,'ranking':'narration','edit_style':'voiceover','uploaded_video':bool(has_video),'weights':{'replay':False},'transcript':segments,'resolution':{'width':width,'height':height,'quality':data['quality']},'clips':[{'file':target.name,'start':0,'end':elapsed,'output_duration':elapsed,'score':1}]}
        pending=out/'analysis.tmp'; pending.write_text(json.dumps(report,ensure_ascii=False),encoding='utf-8'); pending.replace(out/'analysis.json')
        print('Clip render progress: 100%',flush=True)

if __name__=='__main__':
    try: main()
    except Exception:
        print('Voiceover generation failed. Check voice setup, script length and server resources.',file=sys.stderr,flush=True)
        sys.exit(1)
