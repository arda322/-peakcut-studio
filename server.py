"""Private single-user Clipify server."""
import os,json,sys,subprocess,threading,uuid,re,argparse,secrets,shutil,importlib.util,time,base64,hashlib
from http.cookies import SimpleCookie
os.umask(0o077)
import accounts
import social_auth
from pathlib import Path
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from urllib.parse import urlparse,parse_qs
ROOT=Path(__file__).resolve().parent
JOBS=ROOT/'jobs'; JOBS.mkdir(exist_ok=True)
KEY=secrets.token_urlsafe(24); jobs={}; uploads={}; job_owners={}; lock=threading.Lock(); LAN=False
def work(j,src,q):
    folder=JOBS/j
    cmd=[sys.executable,'-u',str(ROOT/'peakcut.py'),str(src),'--out',str(folder),'--count',q['count'],'--length',q['length'],'--quality',q['quality'],'--editing-speed',q.get('editing_speed','fast'),'--playback-speed',q.get('playback_speed','1'),'--font',q['font'],'--model',q['model']]
    cmd.extend(['--layout',q.get('layout','fit')])
    if q.get('language','auto')!='auto': cmd.extend(['--language',q['language']])
    for k,default in [('edit_style','normal'),('camera_position','auto'),('camera_size','25'),('camera_shape','wide'),('screen_framing','fill'),('screen_anchor','center')]:
        cmd.extend(['--'+k.replace('_','-'),q.get(k,default)])
    for k in ('captions','zoom','emoji'):
        if q[k]=='0': cmd.append('--no-'+k)
    try:
        with (folder/'log.txt').open('wb') as log:
            p=subprocess.run(cmd,stdout=log,stderr=subprocess.STDOUT,timeout=7200,cwd=ROOT)
        jobs[j]='done' if p.returncode==0 and (folder/'analysis.json').is_file() else 'error'
    except Exception as e:
        with (folder/'log.txt').open('a') as f: f.write('\nERROR: '+str(e))
        jobs[j]='error'
    finally:
        if isinstance(src,Path): src.unlink(missing_ok=True)
VOICE_RUNTIME=JOBS/'voice-runtime'/'bin'/'python'
VOICE_MODELS=JOBS/'voice-models'
VOICE_IDS=('af_heart','af_sarah','am_adam','am_michael','bf_emma','bm_george')
def voice_ready():
    return VOICE_RUNTIME.is_file() and all((VOICE_MODELS/n).is_file() for n in ('kokoro-v1.0.int8.onnx','voices-v1.0.bin'))

def voice_previews_ready():
    return all((VOICE_MODELS/'previews-v1'/(voice+'.wav')).is_file() for voice in VOICE_IDS)

def voice_work(j):
    folder=JOBS/j
    request=folder/'voice-request.json'
    try:
        with (folder/'log.txt').open('wb') as log:
            proc=subprocess.run([str(VOICE_RUNTIME),'-u',str(ROOT/'voiceover.py'),'--request',str(request),'--out',str(folder),'--models',str(VOICE_MODELS)],stdout=log,stderr=subprocess.STDOUT,timeout=7200,cwd=ROOT)
        jobs[j]='done' if proc.returncode==0 and (folder/'analysis.json').is_file() else 'error'
    except Exception:
        with (folder/'log.txt').open('a') as log: log.write('Voiceover engine unavailable. Check the setup and server resources.')
        jobs[j]='error'
    finally:
        request.unlink(missing_ok=True)
        (folder/'source.video').unlink(missing_ok=True)

class H(BaseHTTPRequestHandler):
    def log_message(self,*args): pass
    server_version='Clipify'
    sys_version=''
    def end_headers(self):
        self.send_header('X-Frame-Options','DENY')
        self.send_header('Referrer-Policy','same-origin' if getattr(self,'path','')=='/editor' else 'no-referrer')
        self.send_header('Permissions-Policy','camera=(), microphone=(), geolocation=(), payment=()')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Cross-Origin-Resource-Policy','same-origin')
        self.send_header('Cross-Origin-Opener-Policy','same-origin')
        super().end_headers()
    def send_html_policy(self,p):
        # Permit only the exact bundled JavaScript, rather than arbitrary inline scripts.
        html=p.read_text(encoding='utf-8')
        scripts=re.findall(r'<script>(.*?)</script>',html,re.S)
        hashes=' '.join("'sha256-"+base64.b64encode(hashlib.sha256(script.encode('utf-8')).digest()).decode('ascii')+"'" for script in scripts)
        self.send_header('Content-Security-Policy',"default-src 'self'; script-src "+(hashes or "'none'")+"; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; media-src 'self' blob:; font-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
    def reply(self,n,d):
        b=json.dumps(d).encode()
        try:
            self.send_response(n); self.send_header('Content-Type','application/json'); self.send_header('Content-Length',str(len(b))); self.send_header('Cache-Control','no-store'); self.send_header('X-Content-Type-Options','nosniff');
            if getattr(self,'_account_cookie',None): self.send_header('Set-Cookie',self._account_cookie)
            self.end_headers(); self.wfile.write(b)
        except (BrokenPipeError,ConnectionResetError,ConnectionAbortedError):
            # A lost response must not roll back an accepted upload or job.
            pass
    def auth(self):
        if not LAN: return True
        try:
            cookies=SimpleCookie(); cookies.load(self.headers.get('Cookie',''))
            token=cookies['peakcut'].value if 'peakcut' in cookies else ''
            return len(token)<=128 and secrets.compare_digest(token.encode('utf-8'),KEY.encode('ascii'))
        except Exception: return False
    def serve(self,p,mime,download=False):
        if not p.is_file(): return self.reply(404,{'error':'File not found'})
        size=p.stat().st_size; a=0; b=size-1; partial=False
        r=self.headers.get('Range')
        if r and mime=='video/mp4':
            m=re.fullmatch(r'bytes=(\d*)-(\d*)',r)
            if not m or not(m[1] or m[2]): return self.reply(416,{'error':'Unsupported range'})
            if m[1]: a=int(m[1]); b=min(b,int(m[2])) if m[2] else b
            else: a=max(0,size-int(m[2]))
            if a>b or a>=size: return self.reply(416,{'error':'Range outside file'})
            partial=True
        self.send_response(206 if partial else 200); self.send_header('Content-Type',mime); self.send_header('Content-Length',str(b-a+1)); self.send_header('Cache-Control','no-store'); self.send_header('X-Content-Type-Options','nosniff'); self.send_header('Accept-Ranges','bytes')
        if mime.startswith('text/html'): self.send_html_policy(p)
        if partial: self.send_header('Content-Range',f'bytes {a}-{b}/{size}')
        if download: self.send_header('Content-Disposition',f'attachment; filename="{p.name}"')
        self.end_headers()
        try:
            with p.open('rb') as f:
                f.seek(a); left=b-a+1
                while left:
                    data=f.read(min(left,1048576))
                    if not data: break
                    self.wfile.write(data); left-=len(data)
        except (BrokenPipeError,ConnectionResetError): pass
    def do_GET(self):
        u=urlparse(self.path); q=parse_qs(u.query)
        if LAN and u.path in ('/','/editor') and secrets.compare_digest(q.get('key',[''])[0].encode('utf-8'),KEY.encode('ascii')):
            secure='; Secure' if os.environ.get('CODESPACE_NAME') or os.environ.get('PEAKCUT_AUTH_ORIGIN','').startswith('https://') else ''
            self.send_response(303); self.send_header('Location',u.path); self.send_header('Set-Cookie',f'peakcut={KEY}; HttpOnly; SameSite=Lax; Path=/; Max-Age=43200'+secure); self.send_header('Cache-Control','no-store'); self.end_headers(); return
        if u.path=='/api/build': return self.reply(200,{'version':'stable-1'})
        if not self.auth():
            if u.path in ('/','/editor','/demo-checkout'):
                b=b'<!doctype html><meta name="viewport" content="width=device-width"><title>Clipify sign in</title><h1>Clipify Video Editor</h1><p>Use the full private HTTPS link printed by fix-and-start.sh in your Codespaces terminal. Do not share its access key.</p>'
                self.send_response(403); self.send_header('Content-Type','text/html; charset=utf-8'); self.send_header('Content-Security-Policy',"default-src 'none'; frame-ancestors 'none'; base-uri 'none'"); self.send_header('Cache-Control','no-store'); self.send_header('Content-Length',str(len(b))); self.end_headers(); self.wfile.write(b); return
            return self.reply(403,{'error':'Use the private link printed by the server.'})
        if u.path=='/' and 'account' in q:
            # Keep OAuth callbacks compatible with the existing editor account dialog.
            state='success' if q.get('account',[''])[0]=='success' else 'failed'
            self.send_response(303); self.send_header('Location','/editor?account='+state); self.send_header('Cache-Control','no-store'); self.end_headers(); return
        if u.path=='/': return self.serve(ROOT/'home.html','text/html; charset=utf-8')
        if u.path=='/editor': return self.serve(ROOT/'index.html','text/html; charset=utf-8')
        if u.path=='/demo-checkout': return self.serve(ROOT/'demo-checkout.html','text/html; charset=utf-8')
        if u.path=='/api/access':
            user=accounts.current(self)
            return self.reply(200,accounts.access_info(user['email'] if user else None))
        if u.path.startswith('/api/voice-preview/'):
            voice=u.path.rsplit('/',1)[-1]
            if voice not in VOICE_IDS: return self.reply(404,{'error':'Unknown voice.'})
            return self.serve(VOICE_MODELS/'previews-v1'/(voice+'.wav'),'audio/wav')
        if u.path=='/api/support': return self.reply(200,{'configured':accounts.support_ready()})
        if u.path=='/api/account': return self.reply(200,{'user':accounts.current(self),'email_ready':accounts.mail_ready(),'social_providers':social_auth.providers()})
        if u.path=='/api/account/oauth/callback': return social_auth.callback(self,q)
        if u.path=='/api/account/oauth/google': return social_auth.start(self,'google')
        if u.path=='/api/account/oauth/apple': return social_auth.start(self,'apple')
        if u.path=='/api/health':
            missing=[n for n in ('numpy','cv2','faster_whisper') if importlib.util.find_spec(n) is None]+[n for n in ('ffmpeg','ffprobe') if not shutil.which(n)]
            return self.reply(200,{'version':'stable-1','voice_ready':voice_ready(),'voice_previews_ready':voice_previews_ready(),'chunk_upload':True,'resume_upload':True,'fast_render':True,'streamer_edit':True,'jynxzi_edit':True,'auto_length':True,'webcam_v2':True,'email_accounts':True,'social_accounts':True,'caption_languages':True,'extended_languages':True,'custom_clip_count':True,'upload_only':True,'editing_speed':True,'playback_speed':True,'max_chunk':8*1024**2,'missing':missing,'ready':not any(n in missing for n in ('numpy','cv2','ffmpeg','ffprobe'))})
        if u.path=='/api/jobs/active':
            user=accounts.current(self)
            if not user: return self.reply(200,{'active':None})
            with lock:
                active=next(({'id':j,'state':state} for j,state in jobs.items() if job_owners.get(j)==user['email'] and state in ('running','uploading')),None)
                if active and active['state']=='uploading' and active['id'] in uploads:
                    entry=uploads[active['id']]
                    active.update(received=(JOBS/active['id']/'source.video').stat().st_size,total=entry['total'])
            return self.reply(200,{'active':active})
        m=re.fullmatch(r'/api/jobs/([a-f0-9]{32})(?:/(clip_\d{2}\.mp4|analysis\.json))?',u.path)
        if not m or m[1] not in jobs: return self.reply(404,{'error':'Job not found'})
        j,name=m.groups(); folder=JOBS/j
        user=accounts.current(self)
        if not user or job_owners.get(j)!=user['email']: return self.reply(404,{'error':'Job not found'})
        if name:
            if jobs[j]!='done':
                report_path=folder/'analysis.json'
                try: completed=json.loads(report_path.read_text(encoding='utf8'))['clips']
                except (OSError,ValueError,KeyError): completed=[]
                if not any(clip.get('file')==name for clip in completed): return self.reply(409,{'error':'Not finished'})
            return self.serve(folder/name,'video/mp4' if name.endswith('.mp4') else 'application/json','download' in q)
        log=''
        if (folder/'log.txt').exists():
            with (folder/'log.txt').open('rb') as f: f.seek(max(0,f.seek(0,2)-10000)); log=f.read().decode(errors='replace')
        try: report=json.loads((folder/'analysis.json').read_text(encoding='utf8'))
        except (OSError,ValueError): report={}
        self.reply(200,{'state':jobs[j],'log':log,'report':report})
    def upload_part(self,j,action,q):
        user=accounts.current(self)
        if not user or job_owners.get(j)!=user['email']: return self.reply(404,{'error':'Upload not found'})
        if action=='cancel':
            with lock:
                if jobs.get(j)=='uploading':
                    uploads.pop(j,None); jobs.pop(j,None); job_owners.pop(j,None); shutil.rmtree(JOBS/j,ignore_errors=True)
            return self.reply(200,{'ok':True})
        try:
            size=int(self.headers.get('Content-Length','0'))
            if action=='chunk':
                offset=int(q.get('offset',['-1'])[0])
                if not 0<size<=8*1024**2 or offset<0: raise ValueError('Invalid upload chunk.')
                data=self.rfile.read(size)
                if len(data)!=size: raise ValueError('Incomplete chunk.')
            else:
                if not 0<=size<=16: raise ValueError('Invalid finish request.')
                self.rfile.read(size)
            with lock:
                if j not in uploads or jobs.get(j)!='uploading':
                    return self.reply(409,{'error':'Upload expired or already finished.'})
                entry=uploads[j]; p=JOBS/j/'source.video'; current=p.stat().st_size
                if action=='chunk':
                    if offset>current or offset+size>entry['total']:
                        return self.reply(409,{'error':'Upload offset mismatch.','received':current})
                    if offset<current:
                        with p.open('rb') as f:
                            f.seek(offset)
                            if offset+size>current or f.read(size)!=data:
                                return self.reply(409,{'error':'Upload chunk does not match previous data.','received':current})
                    else:
                        with p.open('ab') as f: f.write(data)
                    entry['updated']=time.monotonic()
                    return self.reply(200,{'received':p.stat().st_size})
                if current!=entry['total']:
                    return self.reply(409,{'error':'Upload is incomplete.','received':current})
                if entry.get('voiceover') and not voice_ready(): raise accounts.Problem('AI voice engine is not installed.',503)
                accounts.require_edit(user['email'],consume=True,quality=entry['settings']['quality'])
                uploads.pop(j); jobs[j]='running'
                if entry.get('voiceover'):
                    threading.Thread(target=voice_work,args=(j,),daemon=True).start()
                else:
                    threading.Thread(target=work,args=(j,p,entry['settings']),daemon=True).start()
                return self.reply(202,{'id':j})
        except accounts.Problem as e:
            return self.reply(e.status,{'error':str(e)})
        except ValueError as e:
            return self.reply(400,{'error':str(e)})
        except Exception:
            return self.reply(500,{'error':'Upload service unavailable. Try again.'})
    def start_voiceover(self):
        j=None
        try:
            user=accounts.current(self)
            email=user['email'] if user else None
            accounts.require_edit(email)
            if not voice_ready(): raise accounts.Problem('AI voice engine is not installed. Ask the studio owner to run the voice setup.',503)
            size=int(self.headers.get('Content-Length','0'))
            if not 1<=size<=262144 or not self.headers.get('Content-Type','').startswith('application/json'):
                raise ValueError('Invalid narration request.')
            data=json.loads(self.rfile.read(size))
            if not isinstance(data,dict): raise ValueError('Invalid narration request.')
            text=data.get('text')
            if not isinstance(text,str) or not 1<=len(text.strip())<=20000 or any(ord(c)<32 and c not in '\n\r\t' for c in text):
                raise ValueError('Enter 1–20,000 characters.')
            voice=data.get('voice'); quality=data.get('quality'); font=data.get('font'); background=data.get('background')
            speed=float(data.get('speed',1))
            if voice not in VOICE_IDS or quality not in accounts.EXPORT_QUALITIES or font not in ('DejaVu Sans','Arial','Verdana','Impact') or background not in ('dark','blue','purple') or not 0.5<=speed<=2.0 or type(data.get('captions')) is not bool or data.get('authorized') is not True:
                raise ValueError('Invalid voice settings or permission not confirmed.')
            total=data.get('total',0); fingerprint=data.get('fingerprint',''); original_audio=data.get('original_audio','mute')
            if type(total) is not int or not 0<=total<=2*1024**3 or original_audio not in ('mute','quiet') or (total and (not isinstance(fingerprint,str) or not re.fullmatch(r'[a-f0-9]{64}',fingerprint))):
                raise ValueError('Invalid narration video upload.')
            accounts.require_edit(email,quality=quality)
            request={'text':text.strip(),'voice':voice,'quality':quality,'font':font,'background':background,'speed':speed,'captions':data['captions'],'original_audio':original_audio,'has_video':bool(total)}
            with lock:
                for old_id,entry in list(uploads.items()):
                    if time.monotonic()-entry['updated']>7200:
                        uploads.pop(old_id,None); jobs.pop(old_id,None); job_owners.pop(old_id,None); shutil.rmtree(JOBS/old_id,ignore_errors=True)
                    elif total and entry.get('voiceover') and job_owners.get(old_id)==email and entry['total']==total and entry.get('fingerprint')==fingerprint and entry['settings']==request:
                        entry['updated']=time.monotonic()
                        return self.reply(200,{'id':old_id,'received':(JOBS/old_id/'source.video').stat().st_size})
                if any(state in ('running','uploading') for state in jobs.values()):
                    return self.reply(409,{'error':'Finish the existing editing job first.'})
                if total and shutil.disk_usage(JOBS).free<total+256*1024**2: raise ValueError('Not enough disk space.')
                j=uuid.uuid4().hex; folder=JOBS/j; folder.mkdir(mode=0o700)
                (folder/'voice-request.json').write_text(json.dumps(request,ensure_ascii=False),encoding='utf-8')
                if total:
                    (folder/'source.video').touch()
                    jobs[j]='uploading'; job_owners[j]=email
                    uploads[j]={'total':total,'settings':request,'fingerprint':fingerprint,'voiceover':True,'updated':time.monotonic()}
                    return self.reply(201,{'id':j,'received':0})
                accounts.require_edit(email,consume=True,quality=quality)
                jobs[j]='running'; job_owners[j]=email
                threading.Thread(target=voice_work,args=(j,),daemon=True).start()
            return self.reply(202,{'id':j})
        except (accounts.Problem,ValueError,TypeError) as e:
            if j: jobs.pop(j,None); job_owners.pop(j,None); shutil.rmtree(JOBS/j,ignore_errors=True)
            return self.reply(e.status if isinstance(e,accounts.Problem) else 400,{'error':str(e) if isinstance(e,accounts.Problem) else 'Invalid narration request. Check text and voice settings.'})
        except Exception:
            if j: jobs.pop(j,None); job_owners.pop(j,None); shutil.rmtree(JOBS/j,ignore_errors=True)
            return self.reply(500,{'error':'Voiceover service unavailable.'})
    def trusted_post_origin(self):
        # Cross-origin and same-site subdomain requests may not change studio state.
        if self.headers.get('Sec-Fetch-Site') not in (None,'same-origin','none'):
            return False
        origin=self.headers.get('Origin')
        allowed=set()
        configured=os.environ.get('PEAKCUT_AUTH_ORIGIN','').rstrip('/')
        if configured: allowed.add(configured)
        name=os.environ.get('CODESPACE_NAME')
        domain=os.environ.get('GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN')
        if name and domain:
            allowed.add(f'https://{name}-{self.server.server_port}.{domain}')
        # A Codespaces proxy may replace Origin with its local destination.
        # Require browser same-origin metadata AND the editor's public address.
        if name and domain and self.headers.get('Sec-Fetch-Site')=='same-origin':
            public=f'https://{name}-{self.server.server_port}.{domain}'
            local={f'{scheme}://{host}:{self.server.server_port}'
                   for scheme in ('http','https') for host in ('localhost','127.0.0.1','[::1]')}
            if origin in local and self.headers.get('X-Clipify-Origin')==public:
                return True
        if origin=='null': return False
        # Browser requests supply Origin; local terminal clients may omit it.
        return not origin or not allowed or origin in allowed

    def do_POST(self):
        if not self.auth():
            return self.reply(403,{'error':'Private session missing or expired. Allow cookies and reopen the latest private link from jobs/server.log.'})
        if self.headers.get('X-PeakCut')!='1':
            return self.reply(403,{'error':'Missing editor request header. Reload the editor with Ctrl+Shift+R and try again.'})
        if not self.trusted_post_origin():
            site=self.headers.get('Sec-Fetch-Site')
            if site not in (None,'same-origin','none'):
                reason='Cross-site request blocked. Open the editor outside the preview.'
            elif self.headers.get('Origin')=='null':
                reason='Browser hid the website address. Try the private link in a regular browser tab.'
            elif not self.headers.get('X-Clipify-Origin'):
                reason='Editor address missing. Hard refresh with Ctrl+Shift+R.'
            else:
                name=os.environ.get('CODESPACE_NAME')
                domain=os.environ.get('GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN')
                if name and domain and self.headers.get('X-Clipify-Origin')==f'https://{name}-{self.server.server_port}.{domain}':
                    reason='Editor address correct, but forwarding changed the request. Code F1.' if site=='same-origin' else 'Browser site information missing. Code F2.'
                else:
                    reason='Address mismatch. Check that the editor is on the current Codespace port 8765.'
            return self.reply(403,{'error':reason})
        u=urlparse(self.path); j=None
        if u.path=='/api/voiceover': return self.start_voiceover()
        if u.path=='/api/support': return accounts.submit_support(self)
        if u.path=='/api/support/admin':
            user=accounts.current(self)
            if not user or accounts.access_info(user['email'])['state']!='owner': return self.reply(403,{'error':'Owner sign-in required.'})
            return accounts.support_admin(self)
        if u.path.startswith('/api/account/'):
            self._account_cookie=None
            return accounts.post(self,u.path.rsplit('/',1)[-1],LAN)
        m=re.fullmatch(r'/api/uploads/([a-f0-9]{32})/(chunk|finish|cancel)',u.path)
        if m: return self.upload_part(m[1],m[2],parse_qs(u.query))
        if u.path!='/api/jobs': return self.reply(404,{'error':'Not found'})
        user=accounts.current(self)
        try:
            accounts.require_edit(user['email'] if user else None)
            q={k:v[0] for k,v in parse_qs(u.query).items()}; size=int(self.headers.get('Content-Length','0'))
            q.setdefault('layout','fit')
            q.setdefault('language','auto')
            for k,default in [('edit_style','normal'),('camera_position','auto'),('camera_size','25'),('camera_shape','wide'),('screen_framing','fill'),('screen_anchor','center')]: q.setdefault(k,default)
            allowed={'language':('auto','af','am','ar','as','az','ba','be','bg','bn','bo','br','bs','ca','cs','cy','da','de','el','en','es','et','eu','fa','fi','fo','fr','gl','gu','ha','haw','he','hi','hr','ht','hu','hy','id','is','it','ja','jw','ka','kk','km','kn','ko','la','lb','ln','lo','lt','lv','mg','mi','mk','ml','mn','mr','ms','mt','my','ne','nl','nn','no','oc','pa','pl','ps','pt','ro','ru','sa','sd','si','sk','sl','sn','so','sq','sr','su','sv','sw','ta','te','tg','th','tk','tl','tr','tt','uk','ur','uz','vi','yi','yo','zh'),'edit_style':('normal','streamer','jynxzi','debate'),'camera_position':('auto','top-left','top-right','bottom-left','bottom-right','middle-left','middle-right','top-center','bottom-center','center'),'camera_size':('15','20','25','30','35','40'),'camera_shape':('wide','square','portrait'),'screen_framing':('fill','wide'),'screen_anchor':('left','center','right'),'layout':('fit','fill'),'quality':accounts.EXPORT_QUALITIES,'editing_speed':('fast','balanced','quality'),'font':('Arial','DejaVu Sans','Verdana','Impact'),'model':('tiny','base','small'),'captions':('0','1'),'zoom':('0','1'),'emoji':('0','1'),'mode':('upload',),'authorized':('1',)}
            count=q.get('count','1')
            if not re.fullmatch(r'[0-9]{1,2}',count) or not 1<=int(count)<=20: raise ValueError('Choose between 1 and 20 clips.')
            q['count']=str(int(count))
            length=q.get('length','30')
            if length!='auto' and (not re.fullmatch(r'[0-9]{1,3}',length) or not 3<=int(length)<=180): raise ValueError('Choose auto length or 3–180 seconds.')
            q['length']=length
            q.setdefault('editing_speed','fast')
            playback_speed=float(q.get('playback_speed','1'))
            if not .5<=playback_speed<=10: raise ValueError('Choose a video speed from 0.5 to 10.')
            q['playback_speed']=str(playback_speed)
            if any(q.get(k) not in v for k,v in allowed.items()): raise ValueError('Invalid settings or permission not confirmed.')
            accounts.require_edit(user['email'],quality=q['quality'])
            if not 0<size<=2*1024**3: raise ValueError('Upload must be under 2 GB.')
            chunked=q.get('chunked')=='1'
            if chunked:
                total=int(q.get('total','0'))
                if not 0<total<=2*1024**3 or size>16: raise ValueError('Upload must be between 1 byte and 2 GB.')
                self.rfile.read(size)
                fingerprint=q.get('fingerprint','')
                if fingerprint and not re.fullmatch(r'[a-f0-9]{64}',fingerprint): raise ValueError('Invalid file fingerprint.')
            with lock:
                for old_id,entry in list(uploads.items()):
                    if time.monotonic()-entry['updated']>7200:
                        uploads.pop(old_id,None); jobs.pop(old_id,None); job_owners.pop(old_id,None); shutil.rmtree(JOBS/old_id,ignore_errors=True)
                if chunked and fingerprint:
                    for old_id,entry in uploads.items():
                        if job_owners.get(old_id)==user['email'] and jobs.get(old_id)=='uploading' and entry['total']==total and entry['settings']==q:
                            entry['updated']=time.monotonic()
                            return self.reply(200,{'id':old_id,'received':(JOBS/old_id/'source.video').stat().st_size})
                if any(x in ('running','uploading') for x in jobs.values()): return self.reply(409,{'error':'Another job is running or uploading. Finish it first.'})
                if chunked and shutil.disk_usage(JOBS).free<total+256*1024**2: raise ValueError('Not enough disk space for this video.')
                j=uuid.uuid4().hex; folder=JOBS/j; folder.mkdir(); jobs[j]='uploading' if chunked else 'running'; job_owners[j]=user['email']
                if chunked:
                    (folder/'source.video').touch()
                    uploads[j]={'total':total,'settings':q,'updated':time.monotonic()}
            if chunked: return self.reply(201,{'id':j,'received':0})
            src=folder/'source.video'; left=size
            with src.open('wb') as f:
                while left:
                    b=self.rfile.read(min(left,1048576))
                    if not b: raise ValueError('Upload interrupted')
                    f.write(b); left-=len(b)
            accounts.require_edit(user['email'],consume=True,quality=q['quality'])
            threading.Thread(target=work,args=(j,src,q),daemon=True).start(); self.reply(202,{'id':j})
        except accounts.Problem as e:
            if j: uploads.pop(j,None); jobs.pop(j,None); job_owners.pop(j,None); shutil.rmtree(JOBS/j,ignore_errors=True)
            self.reply(e.status,{'error':str(e)})
        except ValueError as e:
            if j: uploads.pop(j,None); jobs.pop(j,None); job_owners.pop(j,None); shutil.rmtree(JOBS/j,ignore_errors=True)
            self.reply(400,{'error':str(e)})
        except Exception:
            if j: uploads.pop(j,None); jobs.pop(j,None); job_owners.pop(j,None); shutil.rmtree(JOBS/j,ignore_errors=True)
            self.reply(500,{'error':'Editing service unavailable. Try again.'})
if __name__=='__main__':
    p=argparse.ArgumentParser(); p.add_argument('--lan',action='store_true'); p.add_argument('--port',type=int,default=8765); a=p.parse_args(); LAN=a.lan
    server=ThreadingHTTPServer(('0.0.0.0' if LAN else '127.0.0.1',a.port),H)
    suffix='?key='+KEY if LAN else ''
    if LAN and os.environ.get('CODESPACE_NAME') and os.environ.get('GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN'):
        print(f"Open private website: https://{os.environ['CODESPACE_NAME']}-{a.port}.{os.environ['GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN']}/{suffix}",flush=True)
    print(f'Open http://127.0.0.1:{a.port}/{suffix}',flush=True)
    server.serve_forever()
