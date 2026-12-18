"""Conservative preflight for uploaded source videos (not a sandbox)."""
import json, math, subprocess
from fractions import Fraction
from pathlib import Path

MAX_SOURCE_BYTES=512*1024**2
MAX_DURATION=1800
MEDIA_OPTIONS=['-protocol_whitelist','file,pipe','-format_whitelist','mov,matroska,webm,avi,mpegts,mpeg,flv,ogg']

def validate_source(path):
    path=Path(path)
    if not path.is_file() or not 0<path.stat().st_size<=MAX_SOURCE_BYTES:
        raise ValueError('Upload an ordinary video no larger than 512 MB.')
    try:
        result=subprocess.run(['ffprobe','-v','error',*MEDIA_OPTIONS,'-show_streams','-show_format','-of','json',str(path)],capture_output=True,text=True,timeout=30,check=True)
        meta=json.loads(result.stdout)
        duration=float(meta['format']['duration'])
        streams=meta['streams']
        videos=[s for s in streams if s.get('codec_type')=='video' and not s.get('disposition',{}).get('attached_pic')]
        if not math.isfinite(duration) or not 0<duration<=MAX_DURATION or not videos or len(streams)>16:
            raise ValueError('Unsupported video duration or stream count.')
        for video in videos:
            width,height=int(video['width']),int(video['height'])
            if not (1<=width<=4096 and 1<=height<=4096 and width*height<=4096*2304):
                raise ValueError('Source video resolution exceeds limits.')
            fps=float(Fraction(video.get('avg_frame_rate','0/1')))
            if not math.isfinite(fps) or not 0<fps<=120:
                raise ValueError('Unsupported video frame rate.')
        return meta
    except (subprocess.SubprocessError,OSError,KeyError,TypeError,ZeroDivisionError,ValueError) as exc:
        raise ValueError('Upload a valid local video (up to 30 minutes, 512 MB, 4K and 120 fps).') from exc
