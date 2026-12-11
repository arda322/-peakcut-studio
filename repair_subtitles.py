"""Install the caption repair without replacing other PeakCut settings."""
from pathlib import Path
from datetime import datetime
import shutil

p = Path("peakcut.py")
if not p.is_file():
    raise SystemExit("Open the PeakCut Studio project folder first.")
s = p.read_text(encoding="utf-8")
compile(s, str(p), "exec")
a = s.index("def captions(")
b = s.index("\ndef streamer_camera(", a)
new = r'''def captions(path,segments,start,end,font,emoji,width,height,playback_speed=1.0):
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Main,{font},76,&H00FFFFFF,&H0000FFFF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,6,2,2,45,45,420,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    events = []
    def add(a,b,text):
        a=max(start,a)
        b=min(end,b)
        if b<=a or not text.strip():
            return
        t1=stamp((a-start)/playback_speed)
        t2=stamp((b-start)/playback_speed)
        if t1!=t2:
            events.append(f"Dialogue: 0,{t1},{t2},Main,,0,0,0,,{text}")

    for seg in segments:
        if seg['end']<=start or seg['start']>=end:
            continue
        words=[w for w in seg.get('words',[]) if w['end']>start and w['start']<end]
        before=len(events)
        for i in range(0,len(words),4):
            group=words[i:i+4]
            raw=' '.join(w['word'] for w in group)
            symbol=''
            if emoji:
                if re.search(r'\b(wow|amazing|incredible)\b',raw,re.I): symbol=' ✨'
                elif re.search(r'\b(laugh|funny|hilarious)\b',raw,re.I): symbol=' 😂'
                elif re.search(r'\b(win|goal|best)\b',raw,re.I): symbol=' 🔥'
            for j,w in enumerate(group):
                text=' '.join((r'{\c&H0000FFFF&}'+esc(x['word'])+r'{\c&H00FFFFFF&}') if k==j else esc(x['word']) for k,x in enumerate(group))
                add(w['start'],w['end']+.12,text+symbol)
        if len(events)==before:
            add(seg['start'],seg['end'],esc(seg.get('text','')))
    path.write_text(header+'\n'.join(events)+'\n',encoding='utf-8-sig')
    print(f"SUBTITLES GENERATED: {len(events)}",flush=True)
    return len(events)

'''
s=s[:a]+new+s[b:]

def change(old,new):
    global s
    if new in s:
        return
    if old not in s:
        raise SystemExit("Repair stopped: expected rendering code not found.")
    s=s.replace(old,new,1)

change("tmp=Path(tmp); captions(", "tmp=Path(tmp); caption_count=captions(")
change("if segments: vf+=',ass=captions.ass'", "if caption_count: vf+=',ass=captions.ass'")
change("timing=f'setpts=PTS/{playback_speed:.6f},' if playback_speed!=1 else ''", "timing=f'setpts=(PTS-STARTPTS)/{playback_speed:.6f},'")
compile(s,str(p),"exec")

# Verify actual caption generation without needing to load Whisper.
import re
from tempfile import TemporaryDirectory
start=s.index("def stamp(")
end=s.index("\ndef streamer_camera(",start)
ns={"re":re}
exec(s[start:end],ns)
with TemporaryDirectory() as d:
    f=Path(d)/"test.ass"
    assert ns["captions"](f,[{"start":11,"end":13,"text":"Caption test","words":[]}],10,15,"Arial",False,720,1280)==1
    assert "Caption test" in f.read_text(encoding="utf-8-sig")

backup=p.with_name(p.name+".caption-backup-"+datetime.now().strftime("%Y%m%d-%H%M%S-%f"))
shutil.copy2(p,backup)
tmp=p.with_name(p.name+".repair-tmp")
tmp.write_text(s,encoding="utf-8")
tmp.replace(p)
print("NEW SUBTITLE ENGINE INSTALLED")
print("Backup:",backup)
