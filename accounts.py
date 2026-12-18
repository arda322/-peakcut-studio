"""Private studio account service. Requires a trusted HTTPS front end in LAN mode."""
import hashlib,hmac,json,os,re,secrets,smtplib,sqlite3,ssl,time
from contextlib import contextmanager
from email.message import EmailMessage
from http.cookies import SimpleCookie
from urllib.parse import urlsplit,parse_qs
from pathlib import Path
from threading import BoundedSemaphore

DATA=Path(__file__).resolve().parent/'jobs'/'accounts'
DATA.mkdir(mode=0o700,parents=True,exist_ok=True)
DATA.chmod(0o700)
DB=DATA/'accounts.sqlite3'
KEYFILE=DATA/'recovery.key'
try:
    fd=os.open(KEYFILE,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,'wb') as f: f.write(secrets.token_bytes(32))
except FileExistsError: pass
KEY=KEYFILE.read_bytes()
if len(KEY)!=32: raise RuntimeError('Invalid account recovery key')
SLOTS=BoundedSemaphore(4)

@contextmanager
def db():
    conn=sqlite3.connect(DB,timeout=10)
    conn.row_factory=sqlite3.Row
    try:
        with conn: yield conn
    finally: conn.close()

with db() as con:
    con.executescript("""
    CREATE TABLE IF NOT EXISTS users(email TEXT PRIMARY KEY,name TEXT NOT NULL,salt TEXT NOT NULL,password TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY,email TEXT NOT NULL,expires INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS codes(email TEXT NOT NULL,purpose TEXT NOT NULL,mac TEXT NOT NULL,expires INTEGER NOT NULL,attempts INTEGER NOT NULL,PRIMARY KEY(email,purpose));
    CREATE TABLE IF NOT EXISTS limits(scope TEXT PRIMARY KEY,start INTEGER NOT NULL,n INTEGER NOT NULL);
    """)
DB.chmod(0o600)

# Private trial and owner entitlements. No payment information is stored here.
with db() as con:
    con.executescript("""
    CREATE TABLE IF NOT EXISTS studio_trial(email TEXT PRIMARY KEY, started INTEGER NOT NULL, day_number INTEGER NOT NULL, used INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS studio_owner(id INTEGER PRIMARY KEY CHECK(id=1), email TEXT NOT NULL);
    """)

def set_studio_owner(raw_email):
    """Run only in the studio owner's private server terminal, never via HTTP."""
    email=email_value(raw_email)
    with db() as con:
        con.execute('BEGIN IMMEDIATE')
        if not con.execute('SELECT 1 FROM users WHERE email=?',(email,)).fetchone():
            raise Problem('Create your studio account first, then run this command again.')
        con.execute('INSERT OR REPLACE INTO studio_owner(id,email) VALUES(1,?)',(email,))
    print('Owner access enabled. This account has unlimited editing access.')

def _access(con,email,now):
    if con.execute('SELECT 1 FROM studio_owner WHERE id=1 AND email=?',(email,)).fetchone():
        return {'state':'owner','can_edit':True,'remaining':None}
    row=con.execute('SELECT * FROM studio_trial WHERE email=?',(email,)).fetchone()
    if not row:
        return {'state':'trial','can_edit':True,'remaining':2,'days_left':7,'expires':None}
    elapsed=max(0,now-row['started'])
    day=elapsed//86400
    expires=row['started']+7*86400
    if now>=expires:
        return {'state':'subscription_required','can_edit':False,'remaining':0,'days_left':0,'expires':expires}
    used=row['used'] if row['day_number']==day else 0
    return {'state':'trial','can_edit':used<2,'remaining':max(0,2-used),'days_left':7-day,'expires':expires,'reset_at':min(expires,row['started']+(day+1)*86400)}

# The server, never the browser, determines the maximum resolution.
QUALITY_LIMITS={'trial':1080,'starter':1080,'pro':1440,'elite':2160,'owner':2160}
EXPORT_QUALITIES=('144','240','360','480','720','1080','1440','2160')

def access_info(email):
    if not email: return {'state':'signed_out','can_edit':False,'max_quality':0}
    with db() as con:
        state=_access(con,email,int(time.time()))
        state['max_quality']=QUALITY_LIMITS.get(state['state'],0)
        return state

def require_edit(email,consume=False,quality=None):
    if not email: raise Problem('Sign in to start your free trial.',401)
    now=int(time.time())
    with db() as con:
        con.execute('BEGIN IMMEDIATE')
        state=_access(con,email,now)
        if quality is not None:
            if quality not in EXPORT_QUALITIES: raise Problem('Invalid export resolution.')
            cap=QUALITY_LIMITS.get(state['state'],0)
            if cap and int(quality)>cap: raise Problem('This export resolution is not included in your access level.',403)
        if state['state']=='owner': return state
        if state['state']=='subscription_required':
            raise Problem('Your seven-day trial has ended. A paid subscription is required. Checkout is not available yet.',402)
        if not state['can_edit']:
            raise Problem('You have used your two free video edits for this trial day. Try again after the daily reset.',429)
        if consume:
            row=con.execute('SELECT * FROM studio_trial WHERE email=?',(email,)).fetchone()
            if row:
                day=max(0,now-row['started'])//86400
                used=row['used'] if row['day_number']==day else 0
                con.execute('UPDATE studio_trial SET day_number=?,used=? WHERE email=?',(day,used+1,email))
            else:
                con.execute('INSERT INTO studio_trial VALUES(?,?,0,1)',(email,now))
        return state

class Problem(Exception):
    def __init__(self,message,status=400): super().__init__(message); self.status=status

def email_value(raw):
    if not isinstance(raw,str): raise Problem('Enter a valid email address.')
    value=raw.strip().lower()
    if len(value)>254 or not re.fullmatch(r'[a-z0-9.!#$%&\x27*+/=?^_\x60{|}~-]+@[a-z0-9-]+(?:\.[a-z0-9-]+)+',value):
        raise Problem('Enter a valid email address.')
    return value

def display_name(raw):
    if not isinstance(raw,str) or not 1<=len(raw.strip())<=40 or any(ord(c)<32 for c in raw):
        raise Problem('Choose a display name from 1 to 40 characters.')
    return raw.strip()

def password_value(raw):
    if not isinstance(raw,str) or not 12<=len(raw)<=128:
        raise Problem('Use a password of 12–128 characters.')
    return raw

def password_hash(password,salt):
    with SLOTS:
        return hashlib.scrypt(password.encode(),salt=bytes.fromhex(salt),n=32768,r=8,p=1,dklen=32,maxmem=64*1024*1024).hex()

def code_mac(email,purpose,code):
    return hmac.new(KEY,('\n'.join((email,purpose,code))).encode(),hashlib.sha256).hexdigest()

def token_hash(token): return hashlib.sha256(token.encode()).hexdigest()

def limit(scope,n,seconds):
    now=int(time.time())
    with db() as con:
        con.execute('BEGIN IMMEDIATE')
        row=con.execute('SELECT start,n FROM limits WHERE scope=?',(scope,)).fetchone()
        if row and now-row['start']<seconds:
            if row['n']>=n: raise Problem('Too many attempts. Try again later.',429)
            con.execute('UPDATE limits SET n=n+1 WHERE scope=?',(scope,))
        else:
            con.execute('INSERT OR REPLACE INTO limits VALUES(?,?,1)',(scope,now))

def signup_verification_required():
    # The production-preparation branch never permits unverified registration.
    return True

def mail_ready():
    return all(os.getenv('PEAKCUT_SMTP_'+k) for k in ('HOST','USER','PASSWORD','FROM'))

def send_code(email,code,purpose):
    if not mail_ready(): raise Problem('Email delivery has not been configured by the studio owner.',503)
    msg=EmailMessage()
    msg['From']=os.environ['PEAKCUT_SMTP_FROM']; msg['To']=email
    msg['Subject']='PeakCut Studio verification code'
    action='create your account' if purpose=='signup' else 'recover your account'
    msg.set_content(f'Your PeakCut Studio code to {action} is {code}.\nIt expires in 10 minutes and can be used once.\nDo not share it. If you did not request this code, ignore this email.')
    deliver_message(msg)

def deliver_message(msg):
    host=os.environ['PEAKCUT_SMTP_HOST']; port=int(os.getenv('PEAKCUT_SMTP_PORT','465'))
    ctx=ssl.create_default_context()
    try:
        if port==465:
            with smtplib.SMTP_SSL(host,port,context=ctx,timeout=15) as smtp:
                smtp.login(os.environ['PEAKCUT_SMTP_USER'],os.environ['PEAKCUT_SMTP_PASSWORD']); smtp.send_message(msg)
        else:
            with smtplib.SMTP(host,port,timeout=15) as smtp:
                smtp.ehlo(); smtp.starttls(context=ctx); smtp.ehlo()
                smtp.login(os.environ['PEAKCUT_SMTP_USER'],os.environ['PEAKCUT_SMTP_PASSWORD']); smtp.send_message(msg)
    except Exception:
        raise Problem('Email delivery failed. Contact the studio owner.',503)

# Private support inbox. Independent of mail and ordinary studio accounts.
SUPPORT_KEY=DATA/'support-admin.key'
def support_key():
    try:
        fd=os.open(SUPPORT_KEY,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        with os.fdopen(fd,'w') as f: f.write(secrets.token_urlsafe(32))
    except FileExistsError: pass
    SUPPORT_KEY.chmod(0o600)
    key=SUPPORT_KEY.read_text().strip()
    if len(key)<32: raise RuntimeError('Invalid support admin key')
    return key

with db() as con:
    con.execute('CREATE TABLE IF NOT EXISTS support_reports(id INTEGER PRIMARY KEY AUTOINCREMENT, created INTEGER NOT NULL, category TEXT NOT NULL, description TEXT NOT NULL, reviewed INTEGER NOT NULL DEFAULT 0)')
    if 'video_url' not in {row['name'] for row in con.execute('PRAGMA table_info(support_reports)')}:
        con.execute("ALTER TABLE support_reports ADD COLUMN video_url TEXT NOT NULL DEFAULT ''")
support_key()

def support_video_url(raw):
    if not isinstance(raw,str) or len(raw)>1000: raise Problem('Enter a valid public YouTube video link.')
    if not raw.strip(): return ''
    u=urlsplit(raw.strip())
    if u.scheme!='https' or u.username or u.password or u.port or u.hostname not in ('youtube.com','www.youtube.com','m.youtube.com','youtu.be'):
        raise Problem('Enter a public HTTPS YouTube video link.')
    if u.hostname=='youtu.be': vid=u.path.strip('/')
    elif u.path=='/watch': vid=parse_qs(u.query).get('v',[''])[0]
    else:
        match=re.fullmatch(r'/(?:shorts|live|embed)/([A-Za-z0-9_-]{11})/?',u.path)
        vid=match.group(1) if match else ''
    if not re.fullmatch(r'[A-Za-z0-9_-]{11}',vid): raise Problem('Enter a valid public YouTube video link.')
    return 'https://www.youtube.com/watch?v='+vid

def support_ready(): return True

def support_json(handler):
    size=int(handler.headers.get('Content-Length','0'))
    if not 1<=size<=12000 or not handler.headers.get('Content-Type','').startswith('application/json'):
        raise Problem('Invalid report request.')
    data=json.loads(handler.rfile.read(size))
    if not isinstance(data,dict): raise Problem('Invalid report request.')
    return data

def submit_support(handler):
    try:
        data=support_json(handler)
        category=data.get('category')
        categories={'upload':'Upload','render':'Video generation','captions':'Captions / language','account':'Sign-in','design':'Website / design','other':'Other'}
        if not isinstance(category,str) or category not in categories: raise Problem('Choose a problem category.')
        report=data.get('report')
        if not isinstance(report,str) or not 10<=len(report.strip())<=2000: raise Problem('Describe the problem in 10–2000 characters.')
        video_url=support_video_url(data.get('video_url',''))
        limit('support-minute',3,60)
        limit('support-hour',12,3600)
        with db() as con:
            con.execute('BEGIN IMMEDIATE')
            con.execute('DELETE FROM support_reports WHERE created<?',(int(time.time())-90*86400,))
            if con.execute('SELECT COUNT(*) FROM support_reports').fetchone()[0]>=1000:
                raise Problem('The report inbox is full. Try again later.',503)
            con.execute('INSERT INTO support_reports(created,category,description,video_url) VALUES(?,?,?,?)',(int(time.time()),categories[category],report.strip(),video_url))
        return handler.reply(200,{'ok':True})
    except Problem as exc: return handler.reply(exc.status,{'error':str(exc)})
    except (ValueError,TypeError,UnicodeError): return handler.reply(400,{'error':'Invalid report request.'})
    except Exception: return handler.reply(503,{'error':'Unable to save report. Try again later.'})

def support_admin(handler):
    try:
        data=support_json(handler)
        limit('support-admin-attempt',30,300)
        key=data.get('key')
        if not isinstance(key,str) or len(key)>128 or not secrets.compare_digest(key.encode(),support_key().encode()):
            raise Problem('Incorrect admin access code.',403)
        action=data.get('action','list')
        with db() as con:
            con.execute('DELETE FROM support_reports WHERE created<?',(int(time.time())-90*86400,))
            if action in ('review','delete'):
                report_id=data.get('id')
                if type(report_id)!=int or report_id<1: raise Problem('Invalid report.')
                if action=='review': con.execute('UPDATE support_reports SET reviewed=1 WHERE id=?',(report_id,))
                else: con.execute('DELETE FROM support_reports WHERE id=?',(report_id,))
            elif action!='list': raise Problem('Unknown admin action.')
            rows=con.execute('SELECT id,created,category,description,reviewed,video_url FROM support_reports ORDER BY reviewed ASC,id DESC LIMIT 1000').fetchall()
        return handler.reply(200,{'reports':[dict(row) for row in rows]})
    except Problem as exc: return handler.reply(exc.status,{'error':str(exc)})
    except (ValueError,TypeError,UnicodeError): return handler.reply(400,{'error':'Invalid inbox request.'})
    except Exception: return handler.reply(503,{'error':'Unable to open report inbox.'})

def request_code(email,purpose):
    if not mail_ready(): raise Problem('Email delivery has not been configured by the studio owner.',503)
    limit('mail-global',25,3600); limit('mail:'+email,1,60)
    limit('mail-hour:'+email,5,3600)
    with db() as con:
        exists=con.execute('SELECT 1 FROM users WHERE email=?',(email,)).fetchone()
    # Identical public responses for registered and unregistered addresses.
    if bool(exists)!=(purpose=='reset'): return
    code=f'{secrets.randbelow(1000000):06d}'
    with db() as con:
        con.execute('INSERT OR REPLACE INTO codes VALUES(?,?,?,?,0)',(email,purpose,code_mac(email,purpose,code),int(time.time())+600))
    try: send_code(email,code,purpose)
    except Problem:
        with db() as con: con.execute('DELETE FROM codes WHERE email=? AND purpose=? AND mac=?',(email,purpose,code_mac(email,purpose,code)))
        raise

def consume_code(email,purpose,code):
    limit('verify-global',120,600); limit('verify:'+email,10,600)
    if not isinstance(code,str) or not re.fullmatch(r'[0-9]{6}',code): raise Problem('Enter the six-digit code.')
    valid=False
    with db() as con:
        con.execute('BEGIN IMMEDIATE')
        row=con.execute('SELECT * FROM codes WHERE email=? AND purpose=?',(email,purpose)).fetchone()
        if row and row['expires']>=int(time.time()) and row['attempts']<5:
            valid=hmac.compare_digest(row['mac'],code_mac(email,purpose,code))
            if valid: con.execute('DELETE FROM codes WHERE email=? AND purpose=?',(email,purpose))
            else: con.execute('UPDATE codes SET attempts=attempts+1 WHERE email=? AND purpose=?',(email,purpose))
    if not valid: raise Problem('Invalid or expired code. Request a new one.')

def cookie_token(handler):
    try:
        cookies=SimpleCookie(); cookies.load(handler.headers.get('Cookie',''))
        return cookies['peakcut_account'].value if 'peakcut_account' in cookies else ''
    except Exception: return ''

def current(handler):
    token=cookie_token(handler)
    if not token or len(token)>128: return None
    with db() as con:
        row=con.execute('SELECT users.email,users.name FROM sessions JOIN users ON sessions.email=users.email WHERE token=? AND expires>?',(token_hash(token),int(time.time()))).fetchone()
    return dict(row) if row else None

def cookie(handler,token='',secure=True):
    age=604800 if token else 0
    handler._account_cookie=f'peakcut_account={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age={age}'+('; Secure' if secure else '')

def end_session(handler):
    token=cookie_token(handler)
    if token and len(token)<=128:
        with db() as con: con.execute('DELETE FROM sessions WHERE token=?',(token_hash(token),))

def login_session(handler,email,secure):
    end_session(handler)
    token=secrets.token_urlsafe(32)
    with db() as con:
        con.execute('DELETE FROM sessions WHERE expires<=?',(int(time.time()),))
        con.execute('INSERT INTO sessions VALUES(?,?,?)',(token_hash(token),email,int(time.time())+604800))
    cookie(handler,token,secure)

def status(handler):
    return handler.reply(200,{'user':current(handler),'email_ready':mail_ready()})

def post(handler,path,secure):
    try:
        size=int(handler.headers.get('Content-Length','0'))
        if not 1<=size<=8192: raise Problem('Invalid account request.')
        if not handler.headers.get('Content-Type','').startswith('application/json'): raise Problem('Invalid account request.')
        data=json.loads(handler.rfile.read(size))
        if not isinstance(data,dict): raise Problem('Invalid account request.')
        if path=='logout':
            end_session(handler); cookie(handler,secure=secure); return handler.reply(200,{'ok':True})
        if path not in ('signup','signup-code','login','reset-code','reset'): raise Problem('Unknown account action.',404)
        email=email_value(data.get('email'))
        if path in ('signup-code','reset-code'):
            request_code(email,'signup' if path=='signup-code' else 'reset')
            return handler.reply(200,{'ok':True,'message':'If this address is eligible, a verification code will be emailed.'})
        password=password_value(data.get('password'))
        if path=='login':
            limit('login-global',120,600); limit('login:'+email,10,600)
            with db() as con: row=con.execute('SELECT * FROM users WHERE email=?',(email,)).fetchone()
            hashed=password_hash(password,row['salt'] if row else '00'*16)
            if not row or not hmac.compare_digest(hashed,row['password']): raise Problem('Email or password is incorrect.',401)
        else:
            name=display_name(data.get('name')) if path=='signup' else None
            if path=='signup':
                # Verify ownership of the email before creating an account.
                limit('signup-global',20,3600); limit('signup:'+email,5,3600)
                consume_code(email,'signup',data.get('code'))
            else:
                consume_code(email,'reset',data.get('code'))
            salt=secrets.token_hex(16); hashed=password_hash(password,salt)
            with db() as con:
                if path=='signup':
                    try: con.execute('INSERT INTO users VALUES(?,?,?,?)',(email,name,salt,hashed))
                    except sqlite3.IntegrityError: raise Problem('Unable to create account. Try signing in or recovering it.')
                else:
                    con.execute('UPDATE users SET salt=?,password=? WHERE email=?',(salt,hashed,email))
                    con.execute('DELETE FROM sessions WHERE email=?',(email,))
        login_session(handler,email,secure)
        return handler.reply(200,{'user':current_user(email)})
    except Problem as exc: return handler.reply(exc.status,{'error':str(exc)})
    except (ValueError,TypeError,UnicodeError): return handler.reply(400,{'error':'Invalid account request.'})
    except Exception: return handler.reply(500,{'error':'Account service unavailable. Contact the studio owner.'})

def current_user(email):
    with db() as con:
        row=con.execute('SELECT email,name FROM users WHERE email=?',(email,)).fetchone()
    return dict(row) if row else None
