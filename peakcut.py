#!/usr/bin/env python3
"""Local automatic editor for footage you own or have permission to edit."""
import argparse, json, math, os, re, shutil, subprocess, sys, tempfile, traceback
from bisect import bisect_right
from pathlib import Path
from urllib.parse import urlparse
import numpy as np

# Keep CPU usage bounded on small Codespaces while using larger machines.
def available_threads():
    try:
        count=len(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        count=os.cpu_count() or 2
    try:
        quota, period=Path('/sys/fs/cgroup/cpu.max').read_text().split()
        if quota!='max': count=min(count,max(1,math.ceil(int(quota)/int(period))))
    except (OSError, ValueError, ZeroDivisionError):
        pass
    return max(1,min(4,count))

CPU_THREADS=available_threads()


def run(cmd, **kw):
    return subprocess.run([str(x) for x in cmd], check=True, **kw)


def probe(p):
    return json.loads(run(['ffprobe','-v','error','-show_format','-show_streams','-of','json',p],capture_output=True,text=True).stdout)


def acquire(source, work):
    if urlparse(source).scheme not in ('http','https'):
        p=Path(source).expanduser().resolve()
        if not p.is_file(): raise ValueError('Video file not found: '+str(p))
        return p, []
    import yt_dlp
    opts={'format':'bv*[height<=1080]+ba/b[height<=1080]/b','outtmpl':str(work/'source.%(ext)s'),'merge_output_format':'mp4','noplaylist':True,'restrictfilenames':True}
    with yt_dlp.YoutubeDL(opts) as ydl:
        info=ydl.extract_info(source, download=True)
    if info.get('_type') in ('playlist','multi_video'): raise ValueError('Provide one video, not a playlist.')
    files=[p for p in work.glob('source.*') if p.suffix.lower() in ('.mp4','.mkv','.webm','.mov','.avi')]
    if len(files)!=1: raise RuntimeError('Could not locate the downloaded video. Use an authorized local MP4 instead.')
    return files[0], info.get('heatmap') or []


def transcribe(audio, model, language):
    from faster_whisper import WhisperModel
    from importlib.metadata import version
    print(f'PeakCut Stable: Whisper {version("faster-whisper")}, PyAV {version("av")}; using FFmpeg PCM input',flush=True)
    print('Transcribing the entire audio with Whisper (model downloads on first use)...',flush=True)
    m=WhisperModel(model,device='cpu',compute_type='int8',cpu_threads=CPU_THREADS,num_workers=1)
    # FFmpeg has already decoded this file to 16 kHz mono signed PCM.
    # Pass samples directly to Whisper to avoid incompatible PyAV decoding APIs.
    import wave
    with wave.open(str(audio),'rb') as wav:
        if wav.getframerate()!=16000 or wav.getnchannels()!=1 or wav.getsampwidth()!=2:
            raise ValueError('Expected 16 kHz mono 16-bit PCM audio.')
        samples=np.frombuffer(wav.readframes(wav.getnframes()),dtype='<i2').astype(np.float32)/32768.0
    segs, _=m.transcribe(samples,word_timestamps=True,vad_filter=True,language=language,beam_size=1,best_of=1)
    return [{'start':s.start,'end':s.end,'text':s.text.strip(),'words':[{'start':w.start,'end':w.end,'word':w.word.strip()} for w in (s.words or []) if w.start is not None and w.end is not None and w.word.strip()]} for s in segs]


def norm(x):
    x=np.asarray(x,dtype=float)
    positive=x[np.isfinite(x)&(x>1e-8)]
    top=np.percentile(positive,90) if len(positive) else 0
    return np.clip(np.nan_to_num(x)/top,0,1) if top>1e-8 else np.zeros_like(x)


def bursts(x, seconds=12):
    # Compare a moment with its recent baseline, rather than rewarding constant loudness.
    x=np.asarray(x,dtype=float)
    ends=np.arange(len(x)); starts=np.maximum(0,ends-seconds)
    sums=np.r_[0.,np.cumsum(x)]
    baseline=(sums[ends]-sums[starts])/np.maximum(1,ends-starts)
    if len(x): baseline[0]=x[0]
    return norm(np.maximum(0,x-baseline))


def analyze(p, duration, audio, segments, heat, layout='fit'):
    n=max(1,math.ceil(duration)); motion=np.zeros(n); screen_motion=np.zeros(n); faces=np.full(n,np.nan)
    print('Scanning video frames, audio energy and replay data...',flush=True)
    # Face tracking is optional; a broken OpenCV install must not block editing.
    prev=None
    detector=None
    try:
        if layout!='fill': raise ImportError('Full-frame layout does not need face tracking')
        import cv2
        cv2.setNumThreads(1)
        candidate=cv2.CascadeClassifier(cv2.data.haarcascades+'haarcascade_frontalface_default.xml')
        if candidate.empty():
            raise RuntimeError('Face cascade could not be loaded')
        detector=candidate
    except Exception as exc:
        if layout=='fill': print(f'Face tracking unavailable; using centered crop: {exc}',flush=True)
    # One small frame per second; expensive face detection only for fill mode.
    proc=subprocess.Popen(['ffmpeg','-v','error','-threads',str(CPU_THREADS),'-i',str(p),'-map','0:v:0','-an','-sn','-filter_threads','1','-vf','fps=1,scale=192:108:flags=fast_bilinear','-f','rawvideo','-pix_fmt','gray','-'],stdout=subprocess.PIPE)
    i=0
    try:
        while True:
            b=proc.stdout.read(192*108)
            if len(b)!=192*108: break
            frame=np.frombuffer(b,dtype=np.uint8).reshape(108,192); sec=min(n-1,i)
            if prev is not None:
                delta=np.abs(frame.astype(np.int16)-prev.astype(np.int16))
                motion[sec]=max(motion[sec],float(delta.mean()))
                screen_motion[sec]=max(screen_motion[sec],float(delta[18:90,40:152].mean()))
            if detector is not None and i%5==0:
                try:
                    found=detector.detectMultiScale(frame,scaleFactor=1.15,minNeighbors=5,minSize=(15,15))
                    if len(found):
                        x,y,w,h=max(found,key=lambda f:f[2]*f[3]); faces[sec]=(x+w/2)/192
                except Exception as exc:
                    print(f'Face tracking disabled; continuing with available crop anchors: {exc}',flush=True)
                    detector=None
            prev=frame; i+=1
            if i%15==0: print(f'Frame analysis: {min(100,int(100*i/n))}% ({min(i,n)}/{n})',flush=True)
    finally:
        proc.stdout.close(); rc=proc.wait()
    if rc: raise RuntimeError('Video frame decoding failed.')
    energy=np.zeros(n)
    if audio:
        import wave
        with wave.open(str(audio),'rb') as wav:
            for j in range(n):
                a=np.frombuffer(wav.readframes(16000),dtype=np.int16).astype(float)/32768
                if len(a): energy[j]=np.sqrt(np.mean(a*a))
    speech=np.zeros(n); hooks=np.zeros(n); payoff=np.zeros(n); replay=np.zeros(n)
    hook_re=re.compile(r"\b(wait|why|how|what if|watch this|look at|you won't believe|guess what|listen|hold on|no way|imagine|did you|what happened|are you serious)\b",re.I)
    payoff_re=re.compile(r"\b(no way|oh my god|oh my gosh|that's crazy|that's insane|wow|finally|actually|i did it|we did it|got it|let's go|hilarious|unbelievable|what just happened|are you kidding|plot twist)\b",re.I)
    filler_re=re.compile(r"^(uh|um|okay|yeah|like|so|alright|you know)[.!?, ]*$",re.I)
    for s in segments:
        a=max(0,int(s['start'])); b=min(n,max(a+1,math.ceil(s['end'])))
        if a>=n or b<=a: continue
        text=s['text'].strip()
        density=min(1,len(text.split())/max(.5,s['end']-s['start'])/3)
        speech[a:b]=np.maximum(speech[a:b],density*(.2 if filler_re.fullmatch(text) else 1.))
        # Hooks matter most when they begin a segment; reactions can occur later.
        strength=min(1.,.55*len(hook_re.findall(text))+.25*text.count('?'))
        hooks[a:min(b,a+3)]=np.maximum(hooks[a:min(b,a+3)],strength)
        reaction=min(1.,.65*len(payoff_re.findall(text))+.25*text.count('!'))
        payoff[a:b]=np.maximum(payoff[a:b],reaction)
    for h in heat:
        try:
            a=max(0,int(h['start_time'])); b=min(n,math.ceil(h['end_time']))
            replay[a:b]=np.maximum(replay[a:b],float(np.clip(h['value'],0,1)))
        except (KeyError,TypeError,ValueError,OverflowError): continue
    signals={'motion':norm(motion),'audio':norm(energy),'speech':speech,'hooks':hooks,'replay':replay,
             'reaction':payoff,'audio_burst':bursts(energy),'motion_burst':bursts(motion),
             'screen_change':bursts(screen_motion,5)*np.clip(screen_motion/18.,0.,1.)}
    weights={'motion':.08,'audio':.07,'speech':.19,'hooks':.15,'replay':0.,
             'reaction':.21,'audio_burst':.18,'motion_burst':.12}
    if replay.max()>0:
        weights={k:v*.50 for k,v in weights.items()}
        weights['replay']=.50
    if not segments:
        weights={k:v for k,v in weights.items()}
        for k in ('speech','hooks','reaction'): weights[k]=0.
        total=sum(weights.values()); weights={k:v/total for k,v in weights.items()}
    score=sum(signals[k]*v for k,v in weights.items())
    return score,faces,signals,weights


def pick(score,duration,length,count,segments,signals=None):
    """Prefer an engaging opening, sustained interest and a satisfying payoff."""
    length=min(duration,length); last=max(0.,duration-length); candidates=[]
    starts={float(x) for x in range(0,max(1,int(last)+1),2)}
    starts.update((0.,last))
    # Try natural speech starts as well as positions just before unusually strong events.
    starts.update(max(0.,min(last,float(s['start'])-.15)) for s in segments)
    peaks=np.flatnonzero((score>=np.r_[0.,score[:-1]])&(score>=np.r_[score[1:],0.])&(score>0))
    for t in peaks:
        starts.add(max(0.,min(last,float(t)-min(2.,length*.15))))
        starts.add(max(0.,min(last,float(t)-length*.65)))
    ordered=sorted((float(s['start']),float(s['end'])) for s in segments)
    begins=[a for a,b in ordered]; ends=np.maximum.accumulate([b for a,b in ordered]) if ordered else []
    def cut(t):
        i=bisect_right(begins,t-.25)-1
        return i>=0 and ends[i]>t+.25
    signals=signals or {}
    speech=signals.get('speech',np.zeros_like(score))
    hooks=signals.get('hooks',np.zeros_like(score))
    reaction=signals.get('reaction',np.zeros_like(score))
    audio=signals.get('audio_burst',np.zeros_like(score))
    motion=signals.get('motion_burst',np.zeros_like(score))
    replay=signals.get('replay',np.zeros_like(score))
    for a in starts:
        b=min(duration,a+length); i=int(a); j=max(i+1,math.ceil(b)); chunk=score[i:j]
        if not len(chunk): continue
        opening=min(j,i+3); later=min(j-1,i+max(1,int(length*.35)))
        hook=max(float(hooks[i:opening].max()),float(audio[i:opening].max())*.65,float(motion[i:opening].max())*.65)
        payoff=max(float(reaction[later:j].max()),float(audio[later:j].max())*.75,float(motion[later:j].max())*.65)
        opening_score=float(chunk[:max(1,opening-i)].mean())
        mean=float(chunk.mean()); peak=float(np.percentile(chunk,90))
        dead=float(np.mean((speech[i:j]<.05)&(chunk<.04))) if segments else float(np.mean(chunk<.04))
        value=.40*mean+.23*peak+.12*opening_score+.11*hook+.10*payoff+.04*float(replay[i:j].max())-.13*dead
        if cut(a): value-=.09
        if cut(b): value-=.06
        candidates.append((max(0.,min(1.,value)),a,b))
    chosen=[]
    for value,a,b in sorted(candidates,key=lambda x:(-x[0],x[1])):
        if any(max(0,min(b,y)-max(a,x))>.12*length for _,x,y in chosen): continue
        chosen.append((value,a,b))
        if len(chosen)>=count: break
    return chosen


def pick_auto(score,duration,count,segments,signals):
    """Compare multiple lengths and favor speech completion and natural cooldown."""
    if duration<=15: return pick(score,duration,duration,count,segments,signals)
    ordered=sorted(segments,key=lambda s:float(s['start']))
    ends=[]
    for i,s in enumerate(ordered):
        e=float(s['end'])
        if not 0<e<=duration: continue
        gap=max(0.,float(ordered[i+1]['start'])-e) if i+1<len(ordered) else duration-e
        complete=s.get('text','').strip().rstrip("\"')").endswith(('.', '!', '?'))
        ends.append((e,min(1.,gap/.65)*.65+.35*complete))
    ends.sort()
    end_times=[x[0] for x in ends]
    activity=np.asarray(score)
    pool=[]
    lengths=sorted(set(min(duration,float(l)) for l in (15,25,40,60,90,120,150,180)))
    for length in lengths:
        for value,a,b in pick(score,duration,length,max(6,count*3),segments,signals):
            original_end=b
            options=[(b,0.)]
            lo=max(a+min(15.,duration),b-7.)
            hi=min(duration,a+180.,b+7.)
            i=bisect_right(end_times,lo-.001); j=bisect_right(end_times,hi)
            for e,quality in ends[i:j]:
                options.append((min(hi,e+.18),quality))
            def ending(option):
                e,quality=option
                k=min(len(activity),max(1,math.ceil(e)))
                before=float(activity[max(0,k-3):k].mean())
                after=float(activity[k:min(len(activity),k+3)].mean()) if k<len(activity) else 0.
                return .08*quality+.04*max(0.,before-after)-.002*abs(e-original_end)
            b,quality=max(options,key=ending)
            value=value+ending((b,quality))+.025*min(1.,(b-a)/60.)
            pool.append((max(0.,min(1.,value)),a,b))
    chosen=[]
    for value,a,b in sorted(pool,key=lambda x:(-x[0],x[1])):
        if any(max(0.,min(b,y)-max(a,x))>.12*min(b-a,y-x) for _,x,y in chosen): continue
        chosen.append((value,a,b))
        if len(chosen)>=count: break
    return chosen



def pick_reactions(score,duration,length,count,segments,signals):
    """Prioritize reaction beginnings over arbitrary highlight windows.

    The selected mode assumes the uploader supplied the streamer's footage;
    it does not identify a speaker or guarantee the exact playback boundary.
    """
    n=len(score)
    if not n or duration<=0: return []
    audio=np.asarray(signals.get('audio_burst',np.zeros(n)))
    screen=np.asarray(signals.get('screen_change',np.zeros(n)))
    speech=np.asarray(signals.get('speech',np.zeros(n)))
    reaction=np.asarray(signals.get('reaction',np.zeros(n)))
    cue=re.compile(r"\b(?:watch this|look at (?:this|that)|let(?:'s| us) (?:watch|see)|play (?:it|this)|what (?:is|was) that|what the|hold on|wait(?: a minute)?|no way|oh my (?:god|gosh)|are you (?:serious|kidding)|that's (?:crazy|insane|wild)|bro|yo|wow)\b",re.I)
    playback_cue=re.compile(r"\b(?:watch this|look at (?:this|that)|let(?:'s| us) (?:watch|see)|play (?:it|this))\b",re.I)
    candidates=[]
    def add(t,confidence,backtrack=True):
        if not 0<=t<duration: return
        i=min(n-1,max(0,int(t)))
        if backtrack:
            # A new screen scene immediately before the reaction may be the
            # actual start of the clip being watched. Don't rewind far.
            recent=[k for k in range(max(1,i-3),i+1) if screen[k]>=.62]
            if recent: t=min(t,float(max(recent)))
        a=max(0.,t-.18)
        j=min(n-1,int(a))
        ahead=min(n,i+5)
        strength=.52*confidence+.20*float(audio[i:ahead].max())+.17*float(screen[j:ahead].max())+.11*float(reaction[i:ahead].max())
        candidates.append((strength,a))
    for s in segments:
        text=s.get('text','')
        words=s.get('words') or []
        for m in cue.finditer(text):
            idx=len(text[:m.start()].split())
            t=float(words[min(idx,len(words)-1)]['start']) if words else float(s['start'])
            # Preserve the start of short reaction sentences, not the middle.
            if t-float(s['start'])<=1.8: t=float(s['start'])
            opening=bool(playback_cue.fullmatch(m.group()))
            confidence=.95 if opening else (.60 if m.group().lower() in ('bro','yo') else .85)
            add(t,confidence,not opening)
    for i in range(n):
        recent_audio=float(audio[max(0,i-3):i].max()) if i else 0.
        recent_screen=float(screen[max(0,i-3):i].max()) if i else 0.
        ahead=min(n,i+4)
        if screen[i]>=.65 and recent_screen<.5 and (float(audio[i:ahead].max())>=.45 or float(speech[i:ahead].max())>=.2):
            add(float(i),.80,False)
        elif audio[i]>=.65 and recent_audio<.45:
            # Useful for a sudden laugh or shout without a recognized phrase.
            add(float(i),.55)
    if not candidates:
        print('No clear reaction onset detected; using general highlight fallback.',flush=True)
        return pick_auto(score,duration,count,segments,signals) if length=='auto' else pick(score,duration,length,count,segments,signals)
    ordered=sorted(segments,key=lambda s:float(s['start']))
    natural=[]
    for i,s in enumerate(ordered):
        e=float(s['end'])
        gap=float(ordered[i+1]['start'])-e if i+1<len(ordered) else duration-e
        if gap>=.55 or s.get('text','').rstrip().endswith(('.', '!', '?')):
            natural.append((e,min(1.,max(0.,gap)/1.5)))
    chosen=[]
    for value,a in sorted(candidates,key=lambda x:(-x[0],x[1])):
        remaining=duration-a
        if remaining<min(3.,duration): continue
        if length=='auto':
            limit=min(duration,a+180.)
            target=min(limit,a+30.)
            options=[(e+.15,q) for e,q in natural if a+min(12.,remaining)<=e+.15<=limit]
            if options:
                def quality(item):
                    e,q=item
                    k=min(n,max(1,math.ceil(e)))
                    before=float(score[max(0,k-3):k].mean())
                    after=float(score[k:min(n,k+3)].mean()) if k<n else 0.
                    return .35*q+.20*max(0.,before-after)-.008*abs(e-target)
                b=max(options,key=quality)[0]
            else: b=target
        else:
            b=min(duration,a+float(length))
        if any(max(0.,min(b,y)-max(a,x))>.12*min(b-a,y-x) or abs(a-x)<3. for _,x,y in chosen): continue
        chosen.append((max(0.,min(1.,value)),a,b))
        if len(chosen)>=count: break
    if not chosen:
        print('Reaction cues were too close to the end; using general highlight fallback.',flush=True)
        return pick_auto(score,duration,count,segments,signals) if length=='auto' else pick(score,duration,length,count,segments,signals)
    return chosen


def stamp(t):
    c=max(0,round(t*100)); return f'{c//360000}:{c//6000%60:02}:{c//100%60:02}.{c%100:02}'


def esc(s):
    return s.replace('\\','／').replace('{','(').replace('}',')').replace('\n',' ')


def captions(path,segments,start,end,font,emoji,width,height,playback_speed=1.0):
    # ASS subtitle layers with active word highlighting, burned in by libass.
    size=max(10,round(height*.038)); margin=round(height*.23)
    edge=max(4,round(width*65/720)); outline=max(1,round(height*5/1280)); shadow=max(0,round(height*2/1280))
    header=f'''[Script Info]\nScriptType: v4.00+\nPlayResX: {width}\nPlayResY: {height}\nWrapStyle: 0\nScaledBorderAndShadow: yes\n[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\nStyle: Main,{font},{size},&H00FFFFFF,&H0000FFFF,&H00101010,&H80000000,-1,0,0,0,100,100,0,0,1,{outline},{shadow},2,{edge},{edge},{margin},1\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n'''
    events=[]
    for s in segments:
        words=[w for w in s['words'] if w['end']>start and w['start']<end]
        groups=[]; group=[]
        for w in words:
            if group and (len(group)>=4 or len(' '.join(x['word'] for x in group+[w]))>24 or w['start']-group[-1]['end']>.5): groups.append(group); group=[]
            group.append(w)
        if group: groups.append(group)
        for group in groups:
            raw=' '.join(w['word'] for w in group)
            symbol=''
            if emoji:
                if re.search(r'\b(wow|amazing|incredible)\b',raw,re.I): symbol=' ✨'
                elif re.search(r'\b(laugh|funny|hilarious)\b',raw,re.I): symbol=' 😂'
                elif re.search(r'\b(win|goal|best)\b',raw,re.I): symbol=' 🔥'
            for i,w in enumerate(group):
                a=max(start,w['start']); b=min(end,group[i+1]['start'] if i+1<len(group) else w['end']+.12)
                if b-a<.02: continue
                txt=' '.join((r'{\c&H0000E8FF&}'+esc(x['word'])+r'{\c&H00FFFFFF&}') if i==j else esc(x['word']) for j,x in enumerate(group))+symbol
                events.append(f'Dialogue: 0,{stamp((a-start)/playback_speed)},{stamp((b-start)/playback_speed)},Main,,0,0,0,,{txt}')
    path.write_text(header+'\n'.join(events)+'\n',encoding='utf-8-sig')


def sample_faces(p,start,end,source_width,source_height):
    """Find a recurring face anywhere in the source, not just fixed corner boxes."""
    W,H=source_width,source_height
    samples=[]
    try:
        import cv2
        cv2.setNumThreads(1)
        def load(name):
            model=cv2.CascadeClassifier(cv2.data.haarcascades+name)
            return None if model.empty() else model
        front=load('haarcascade_frontalface_default.xml')
        alt=load('haarcascade_frontalface_alt2.xml')
        profile=load('haarcascade_profileface.xml')
        if front is None and alt is None: raise RuntimeError('No face model')
        sw=min(W,1280); sh=max(2,round(H*sw/W))
        for frac in (.06,.18,.32,.48,.64,.80,.94):
            at=start+(end-start)*frac
            try:
                raw=run(['ffmpeg','-v','error','-threads',str(CPU_THREADS),'-ss',f'{at:.3f}','-i',p,'-map','0:v:0','-frames:v','1','-an','-vf',f'scale={sw}:{sh}:flags=fast_bilinear','-f','rawvideo','-pix_fmt','gray','-'],capture_output=True,timeout=15).stdout
                if len(raw)!=sw*sh: continue
                frame=cv2.equalizeHist(np.frombuffer(raw,dtype=np.uint8).reshape(sh,sw))
                found=[]
                for detector,flipped in ((front,False),(alt,False),(profile,False),(profile,True)):
                    if detector is None: continue
                    view=cv2.flip(frame,1) if flipped else frame
                    for x,y,w,h in detector.detectMultiScale(view,scaleFactor=1.10,minNeighbors=5,minSize=(14,14)):
                        if flipped: x=sw-x-w
                        f=((x+w/2)/sw,(y+h/2)/sh,w/sw,h/sh)
                        if f[2]>.65 or f[3]>.85: continue
                        if not any(abs(f[0]-g[0])<.035 and abs(f[1]-g[1])<.035 for g in found):
                            found.append(f)
                samples.append(found)
            except Exception as exc:
                print(f'Webcam sample skipped: {exc}',flush=True)
    except Exception as exc:
        print(f'Webcam face detection unavailable: {exc}',flush=True)
    return samples

def debate_filter(samples,source_size,width,height,timing,fps):
    W,H=source_size
    top=2*round(height*.30/2)
    left_width=2*round(width/4)
    panels=[]
    crops=[]
    for i,w in enumerate((left_width,width-left_width)):
        picks=[]
        for frame in samples:
            side=[f for f in frame if int(f[0]>=.5)==i]
            if side: picks.append(max(side,key=lambda f:f[2]))
        x,y,_,size=np.median(picks,axis=0) if picks else (.25+.5*i,.5,0,.4)
        ch=max(2,int(min(H,max(.58,2.5*size)*H,W*.5*top/w)//2)*2)
        cw=max(2,int(min(W*.5,ch*w/top)//2)*2)
        left=int(np.clip(x*W-cw/2,i*W/2,(i+1)*W/2-cw)//2)*2
        upper=int(np.clip(y*H-ch*.44,0,H-ch)//2)*2
        crops.append([left,upper,cw,ch])
        panels.append(f'[s{i}]crop={cw}:{ch}:{left}:{upper},scale={w}:{top},setsar=1[p{i}]')
    graph=f'[0:v:0]{timing}fps={fps},split=3[s0][s1][full];'+';'.join(panels)+';[p0][p1]hstack=inputs=2[row];'
    graph+=(f'[full]scale={width}:{height-top}:force_original_aspect_ratio=decrease:force_divisible_by=2,'
            f'pad={width}:{height-top}:(ow-iw)/2:(oh-ih)/2:color=0x101018,setsar=1[scene];[row][scene]vstack=inputs=2')
    return graph,{'crops':crops}

def streamer_camera(p,start,end,source_width,source_height,position,size,shape):
    W,H=source_width,source_height
    samples=sample_faces(p,start,end,W,H)
    corners={'top-left':(0,0),'top-right':(1,0),'bottom-left':(0,1),'bottom-right':(1,1),'middle-left':(0,.5),'middle-right':(1,.5),'top-center':(.5,0),'bottom-center':(.5,1),'center':(.5,.5)}
    rw=min(W,max(2,W*float(size)/100))
    aspect={'wide':16/9,'square':1.,'portrait':.75}[shape]
    rh=min(H,rw/aspect)
    def region(pos):
        ax,ay=corners[pos]
        return ((W-rw)*ax/W,(H-rh)*ay/H,rw/W,rh/H)
    def matches(pos):
        x,y,w,h=region(pos)
        return [max(hits,key=lambda f:f[2]*f[3]) for sample in samples if (hits:=[f for f in sample if x<=f[0]<=x+w and y<=f[1]<=y+h])]
    detected=False
    found=[]
    if position=='auto':
        # Stable clusters reject brief moving faces in gameplay. Edges are a soft
        # preference, never a hard constraint, so inset and centered cams work.
        clusters=[]
        for sample in samples:
            for f in sample:
                group=[]
                for other in samples:
                    hits=[g for g in other if abs(g[0]-f[0])<=max(.035,f[2]*.7) and abs(g[1]-f[1])<=max(.045,f[3]*.7) and .4<=g[2]/f[2]<=2.5]
                    if hits: group.append(min(hits,key=lambda g:abs(g[0]-f[0])+abs(g[1]-f[1])))
                if group:
                    arr=np.asarray(group); fx,fy,fw,fh=np.median(arr,axis=0)
                    edge=1-2*min(fx,1-fx,fy,1-fy)
                    stability=float(np.std(arr[:,0])+np.std(arr[:,1]))
                    merit=len(group)+.65*edge-3*stability+.25*min(1.,fw/.045)
                    clusters.append((merit,group))
        if clusters:
            found=max(clusters,key=lambda x:x[0])[1]
            detected=True
            fx,fy,fw,fh=np.median(np.asarray(found),axis=0)
            # Estimate the local webcam area around the actual face, including
            # insets that are not flush against a source edge.
            rw=max(rw,fw*W*1.9); rh=max(rh,fh*H*1.65)
            rw=min(W,rw); rh=min(H,rh)
            rx=max(0.,min(W-rw,fx*W-rw/2))/W
            ry=max(0.,min(H-rh,fy*H+fh*H*.12-rh/2))/H
            rw_n,rh_n=rw/W,rh/H
            position='auto-face'
            print(f'Auto webcam found at {fx:.0%} across / {fy:.0%} down ({len(found)} sampled frames). Verify preview.',flush=True)
        else:
            position='top-left'
            print('WARNING: No face detected. Using top-left fallback; manually select the real camera location.',flush=True)
            rx,ry,rw_n,rh_n=region(position)
    else:
        rx,ry,rw_n,rh_n=region(position)
        found=matches(position)
        detected=bool(found)
    target=2.25
    # Maintain the entire face height with room around it. The panel is wide,
    # so use surrounding pixels instead of cutting the forehead or chin.
    cw=min(rw_n*W,rh_n*H*target); ch=cw/target
    if found:
        fx,fy,fw,fh=np.median(np.asarray(found),axis=0)
        needed=max(fh*H*1.45,fw*W*1.55/target)
        if position=='auto-face':
            ch=min(H,W/target,max(needed,min(ch,needed*1.25)))
            cw=ch*target
            rx=ry=0.; rw_n=rh_n=1.
        else:
            ch=min(ch,needed); cw=ch*target
        cx=fx*W; cy=fy*H+fh*H*.08
    else:
        cx=(rx+rw_n/2)*W; cy=(ry+rh_n/2)*H
    def even(v): return max(2,2*int(v/2))
    cw=even(cw); ch=even(ch)
    x=2*int(max(rx*W,min((rx+rw_n)*W-cw,cx-cw/2))/2)
    y=2*int(max(ry*H,min((ry+rh_n)*H-ch,cy-ch/2))/2)
    return (max(0,min(W-cw,x)),max(0,min(H-ch,y)),cw,ch),position,detected


def render(p,out,segments,faces,start,end,font,emoji,width,height,zoom,layout='fit',edit_style='normal',camera_position='auto',camera_size='25',camera_shape='wide',screen_framing='fill',screen_anchor='center',source_size=None,editing_speed='fast',playback_speed=1.0):
    camera_info=None
    # Full-frame mode fits the complete source into the portrait canvas.
    # Fill mode crops horizontally; zoom is optional and intentionally disabled in fit mode.
    fs=faces[int(start):math.ceil(end)]; valid=fs[np.isfinite(fs)]; anchor=float(np.median(valid)) if len(valid) else .5
    with tempfile.TemporaryDirectory(prefix='peakcut_render_') as tmp:
        tmp=Path(tmp); captions(tmp/'captions.ass',segments,start,end,font,emoji,width,height,playback_speed)
        fps=24 if height>=1920 else 30
        timing=f'setpts=PTS/{playback_speed:.6f},' if playback_speed!=1 else ''
        output_duration=(end-start)/playback_speed
        audio_filters=[]
        if playback_speed!=1:
            tempo=playback_speed
            chain=[]
            while tempo>2:
                chain.append('atempo=2'); tempo/=2
            chain.append(f'atempo={tempo:.6f}')
            audio_filters=['-af',','.join(chain)]
        if edit_style=='debate':
            vf,camera_info=debate_filter(sample_faces(p,start,end,*source_size),source_size,width,height,timing,fps)
        elif edit_style in ('streamer','jynxzi'):
            if source_size is None: raise ValueError('Missing source video dimensions')
            (x,y,cw,ch),position,detected=streamer_camera(p,start,end,*source_size,camera_position,camera_size,camera_shape)
            camera_info={'position':position,'detected':detected,'fallback':camera_position=='auto' and not detected,'crop':[x,y,cw,ch]}
            # Both split-screen panels need even dimensions for yuv420p.
            top=2*round(height/8); bottom=height-top
            anchor_x={'left':0.0,'center':0.5,'right':1.0}[screen_anchor]
            if screen_framing=='wide':
                # Preserve most of the screen, with a modest 6% push-in.
                screen=(f"scale={width}:{bottom}:force_original_aspect_ratio=decrease:force_divisible_by=2:flags=fast_bilinear,"
                        f"scale=ceil(iw*1.06/2)*2:ceil(ih*1.06/2)*2:flags=fast_bilinear,"
                        f"crop='min(iw,{width})':'min(ih,{bottom})':'(iw-ow)*{anchor_x}':(ih-oh)/2,"
                        f"pad={width}:{bottom}:(ow-iw)/2:(oh-ih)/2:color=0x101018")
            else:
                # Portrait fill necessarily removes some sides of a wide screen.
                screen=(f"scale={math.ceil(width*1.05/2)*2}:{math.ceil(bottom*1.05/2)*2}:force_original_aspect_ratio=increase:force_divisible_by=2:flags=fast_bilinear,"
                        f"crop={width}:{bottom}:'(iw-ow)*{anchor_x}':(ih-oh)/2")
            vf=(f"[0:v:0]{timing}fps={fps},split=2[cam][game];"
                f"[cam]crop={cw}:{ch}:{x}:{y},scale={width}:{top}:force_original_aspect_ratio=increase:force_divisible_by=2:flags=fast_bilinear,"
                f"crop={width}:{top},setsar=1[face];"
                f"[game]{screen},setsar=1[screen];"
                f"[face][screen]vstack=inputs=2")
        elif layout=='fit':
            vf=(f"{timing}fps={fps},scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2:flags=fast_bilinear,"
                f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=0x101018,setsar=1")
        else:
            vf=(f"{timing}fps={fps},scale={width}:{height}:force_original_aspect_ratio=increase:force_divisible_by=2:flags=fast_bilinear,"
                f"crop={width}:{height}:'max(0,min(iw-ow,iw*{anchor:.4f}-ow/2))':(ih-oh)/2,setsar=1")
            if zoom:
                z="1+0.06*pow(sin(PI*t/6),2)"
                vf+=(f",scale=w='ceil({width}*({z})/2)*2':h='ceil({height}*({z})/2)*2':eval=frame:flags=fast_bilinear,"
                     f"crop={width}:{height}:(iw-ow)/2:(ih-oh)/2,setsar=1")
        if segments: vf+=',ass=captions.ass'
        if edit_style in ('streamer','jynxzi','debate'):
            filters=['-filter_complex_threads','1','-filter_complex',vf+'[outv]','-map','[outv]','-map','0:a:0?']
        else:
            filters=['-map','0:v:0','-map','0:a:0?','-filter_threads','1','-vf',vf]
        cmd=['ffmpeg','-hide_banner','-loglevel','error','-y','-threads',str(CPU_THREADS),'-ss',f'{start:.3f}','-t',f'{end-start:.6f}','-i',str(p),'-t',f'{output_duration:.6f}',
             *filters,*audio_filters,'-c:v','libx264','-threads',str(CPU_THREADS),'-preset',{'fast':'ultrafast','balanced':'veryfast','quality':'medium'}[editing_speed],'-crf','21',
             '-pix_fmt','yuv420p','-c:a','aac','-b:a','128k','-movflags','+faststart','-progress','pipe:1','-nostats',str(out)]
        with subprocess.Popen(cmd,cwd=tmp,stdout=subprocess.PIPE,text=True) as proc:
            last=-5
            for line in proc.stdout:
                if line.startswith('out_time_us='):
                    try: percent=max(0,min(99,int(100*int(line.split('=',1)[1])/(1e6*max(.1,output_duration)))))
                    except ValueError: continue
                    if percent>=last+5:
                        print(f'Clip render progress: {percent}%',flush=True); last=percent
            if proc.wait(): raise RuntimeError('FFmpeg rendering failed; check the processing log.')
        print('Clip render progress: 100%',flush=True)
    return camera_info


def main():
    ap=argparse.ArgumentParser(description=__doc__); ap.add_argument('source',nargs='?',help='Local video or authorized video URL'); ap.add_argument('--out',default='clips'); ap.add_argument('--count',type=int,default=1); ap.add_argument('--length',default='30',help='Seconds (3–180), or auto'); ap.add_argument('--model',default='base'); ap.add_argument('--language',default=None); ap.add_argument('--font',default='DejaVu Sans'); ap.add_argument('--quality',choices=['144','240','360','480','720','1080','1440','2160'],default='720'); ap.add_argument('--editing-speed',choices=['fast','balanced','quality'],default='fast'); ap.add_argument('--playback-speed',type=float,default=1.0); ap.add_argument('--layout',choices=['fit','fill'],default='fit'); ap.add_argument('--edit-style',choices=['normal','streamer','jynxzi','debate'],default='normal'); ap.add_argument('--camera-position',choices=['auto','top-left','top-right','bottom-left','bottom-right','middle-left','middle-right','top-center','bottom-center','center'],default='auto'); ap.add_argument('--camera-size',choices=['15','20','25','30','35','40'],default='25'); ap.add_argument('--camera-shape',choices=['wide','square','portrait'],default='wide'); ap.add_argument('--screen-framing',choices=['fill','wide'],default='fill'); ap.add_argument('--screen-anchor',choices=['left','center','right'],default='center'); ap.add_argument('--no-emoji',action='store_true'); ap.add_argument('--no-zoom',action='store_true'); ap.add_argument('--no-captions',action='store_true',help='Skip Whisper explicitly (audio/motion/replay analysis still runs)'); ap.add_argument('--replay-json',help='Optional JSON file containing start_time, end_time, value entries for your video'); args=ap.parse_args()
    if not args.source: args.source=input('Paste your authorized video URL or file path: ').strip().strip('"')
    if not args.source: ap.error('A video is required.')
    if args.length!='auto':
        try: args.length=float(args.length)
        except ValueError: ap.error('Length must be auto or a number of seconds.')
        if not 3<=args.length<=180: ap.error('Choose 3–180 seconds.')
    if not .5<=args.playback_speed<=10: ap.error('Choose a playback speed from 0.5 to 10.')
    if not 1<=args.count<=20: ap.error('Choose 1–20 clips.')
    if any(c in args.font for c in ',\r\n'): ap.error('Invalid font name.')
    if not all(shutil.which(x) for x in ('ffmpeg','ffprobe')): raise RuntimeError('Install FFmpeg and ffprobe, then restart your terminal.')
    out=Path(args.out).expanduser().resolve(); out.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='peakcut_') as temp:
        work=Path(temp); p,heat=acquire(args.source,work)
        if args.replay_json: heat=json.loads(Path(args.replay_json).read_text())
        meta=probe(p); duration=float(meta['format']['duration']); streams=meta['streams']
        if not any(s['codec_type']=='video' for s in streams) or duration<=0: raise ValueError('Input must contain a video with a known duration.')
        audio=None; segments=[]
        if any(s['codec_type']=='audio' for s in streams):
            audio=work/'audio.wav'; run(['ffmpeg','-v','error','-y','-i',p,'-vn','-ac','1','-ar','16000','-c:a','pcm_s16le',audio])
            if not args.no_captions or args.edit_style=='jynxzi': segments=transcribe(audio,args.model,args.language)
        if not segments: print('No speech captions available (no speech/audio or captions explicitly disabled).',flush=True)
        video_stream=next(s for s in streams if s['codec_type']=='video'); source_size=(int(video_stream['width']),int(video_stream['height']))
        if args.edit_style in ('streamer','jynxzi','debate'):
            # Rotation metadata can change the decoded coordinate system.
            rotation=next((d.get('rotation',0) for d in video_stream.get('side_data_list',[]) if 'rotation' in d),0)
            if abs(int(rotation))%180==90: source_size=source_size[::-1]
        score,faces,signals,weights=analyze(p,duration,audio,segments,heat,args.layout if args.edit_style=='normal' else 'fit')
        print('Replay data available.' if weights['replay'] else 'No replay data available; using content signals.',flush=True)
        print('Ranking highlights by opening hook, reactions, activity bursts, replay and clean boundaries...',flush=True)
        if args.edit_style=='jynxzi':
            print('Streamer Reactions mode: looking for playback cues and the beginning of reactions...',flush=True)
            chosen=pick_reactions(score,duration,args.length,args.count,segments,signals)
        elif args.length=='auto':
            print('Auto length: comparing 15–180 second highlights and natural endings...',flush=True)
            chosen=pick_auto(score,duration,args.count,segments,signals)
        else: chosen=pick(score,duration,args.length,args.count,segments,signals)
        width,height={'144':(144,256),'240':(240,426),'360':(360,640),'480':(480,854),'720':(720,1280),'1080':(1080,1920),'1440':(1440,2560),'2160':(2160,3840)}[args.quality]
        print(f'Export resolution: {width} x {height}',flush=True)
        report={'duration':duration,'resolution':{'width':width,'height':height,'quality':args.quality},'ranking':'reaction-onset-v1' if args.edit_style=='jynxzi' else 'highlight-v2','edit_style':args.edit_style,'playback_speed':args.playback_speed,'weights':weights,'transcript':segments,'clips':[]}
        for i,(value,a,b) in enumerate(chosen,1):
            target=out/f'clip_{i:02}.mp4'; print(f'Rendering {i}/{len(chosen)}: {a:.1f}–{b:.1f}s',flush=True)
            camera_info=render(p,target,[] if args.no_captions else segments,faces,a,b,args.font,not args.no_emoji,width,height,not args.no_zoom,args.layout,args.edit_style,args.camera_position,args.camera_size,args.camera_shape,args.screen_framing,args.screen_anchor,source_size,args.editing_speed,args.playback_speed)
            report['clips'].append({'file':target.name,'start':a,'end':b,'output_duration':round((b-a)/args.playback_speed,3),'playback_speed':args.playback_speed,'score':round(value,3),'camera':camera_info,'signals':{k:round(float(v[int(a):math.ceil(b)].mean()),3) for k,v in signals.items()}})
            pending=out/'analysis.tmp'; pending.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8'); pending.replace(out/'analysis.json')
        print(f'Finished. {len(chosen)} MP4 clip(s) and analysis.json saved in {out}',flush=True)

if __name__=='__main__':
    try: main()
    except KeyboardInterrupt: sys.exit('Cancelled.')
    except Exception as e:
        traceback.print_exc()
        sys.exit(f'ERROR: {e}')
