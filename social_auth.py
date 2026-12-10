"""Optional social sign-in via configured Supabase Auth, server-side PKCE."""
import base64,hashlib,json,os,re,secrets,time
from http.cookies import SimpleCookie
from urllib.parse import urlencode,urlparse,parse_qs
from urllib.request import Request,build_opener,HTTPRedirectHandler
import accounts

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs): return None

def configuration():
    url=os.getenv('PEAKCUT_AUTH_URL','').rstrip('/')
    key=os.getenv('PEAKCUT_AUTH_KEY','')
    origin=os.getenv('PEAKCUT_AUTH_ORIGIN','').rstrip('/')
    if not origin and os.getenv('CODESPACE_NAME') and os.getenv('GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN'):
        origin='https://'+os.environ['CODESPACE_NAME']+'-8765.'+os.environ['GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN']
    # Only use the configured Supabase project and an explicit HTTPS callback origin.
    if not re.fullmatch(r'https://[a-z0-9-]+\.supabase\.co',url) or not key or not re.fullmatch(r'https://[a-zA-Z0-9.-]+(?::[0-9]+)?',origin): return None
    return url,key,origin

def providers():
    if not configuration(): return []
    return [p for p in ('google','apple') if p in os.getenv('PEAKCUT_SOCIAL_PROVIDERS','').split(',')]

with accounts.db() as con:
    con.execute('CREATE TABLE IF NOT EXISTS oauth_flows (state TEXT PRIMARY KEY,verifier TEXT NOT NULL,provider TEXT NOT NULL,expires INTEGER NOT NULL)')
    con.execute('CREATE TABLE IF NOT EXISTS social_links (provider TEXT NOT NULL,subject TEXT NOT NULL,email TEXT NOT NULL,PRIMARY KEY(provider,subject))')

def redirect(handler,location,cookies=()):
    handler.send_response(303)
    handler.send_header('Location',location)
    handler.send_header('Cache-Control','no-store')
    handler.send_header('Referrer-Policy','no-referrer')
    for cookie in cookies:
        if cookie: handler.send_header('Set-Cookie',cookie)
    handler.end_headers()

def flow_cookie(state='',age=0):
    return f'peakcut_oauth={state}; Path=/api/account/oauth/callback; HttpOnly; Secure; SameSite=Lax; Max-Age={age}'

def start(handler,provider):
    try:
        if provider not in providers(): raise accounts.Problem('This sign-in provider has not been configured.',503)
        accounts.limit('oauth-global',100,600)
        url,key,origin=configuration()
        state=secrets.token_urlsafe(32)
        verifier=secrets.token_urlsafe(48)
        challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
        with accounts.db() as con:
            con.execute('DELETE FROM oauth_flows WHERE expires<=?',(int(time.time()),))
            con.execute('INSERT INTO oauth_flows VALUES(?,?,?,?)',(accounts.token_hash(state),verifier,provider,int(time.time())+600))
        params=urlencode({'provider':provider,'redirect_to':origin+'/api/account/oauth/callback','code_challenge':challenge,'code_challenge_method':'s256'})
        return redirect(handler,url+'/auth/v1/authorize?'+params,(flow_cookie(state,600),))
    except accounts.Problem as e: return handler.reply(e.status,{'error':str(e)})

def request(path,body=None,token=None):
    url,key,_=configuration()
    headers={'apikey':key,'Accept':'application/json'}
    if token: headers['Authorization']='Bearer '+token
    if body is not None: headers['Content-Type']='application/json'
    req=Request(url+'/auth/v1/'+path,data=json.dumps(body).encode() if body is not None else None,headers=headers)
    with build_opener(NoRedirect()).open(req,timeout=15) as response:
        return json.loads(response.read(512000))

def callback(handler,query):
    try:
        if not configuration(): raise ValueError('not configured')
        jar=SimpleCookie(); jar.load(handler.headers.get('Cookie',''))
        state=jar['peakcut_oauth'].value
        if len(state)>128: raise ValueError('invalid state')
        code=query.get('code',[''])[0]
        if not code or len(code)>2048: raise ValueError('missing code')
        with accounts.db() as con:
            con.execute('BEGIN IMMEDIATE')
            flow=con.execute('SELECT * FROM oauth_flows WHERE state=? AND expires>?',(accounts.token_hash(state),int(time.time()))).fetchone()
            con.execute('DELETE FROM oauth_flows WHERE state=?',(accounts.token_hash(state),))
        if not flow: raise ValueError('expired flow')
        session=request('token?grant_type=pkce',{'auth_code':code,'code_verifier':flow['verifier']})
        user=request('user',token=session['access_token'])
        provider=flow['provider']
        # Trust the server-verified provider identity, not editable user metadata.
        identity=next((i for i in user.get('identities',[]) if i.get('provider')==provider),None)
        if not identity or not user.get('email_confirmed_at'): raise ValueError('unverified identity')
        data=identity.get('identity_data') or {}
        email=accounts.email_value(user.get('email'))
        if accounts.email_value(data.get('email'))!=email or str(data.get('email_verified')).lower()!='true': raise ValueError('unverified email')
        subject=str(identity.get('identity_id') or identity.get('id') or '')
        if not subject or len(subject)>256: raise ValueError('invalid subject')
        name=str(data.get('full_name') or data.get('name') or 'Studio user').strip()[:40] or 'Studio user'
        with accounts.db() as con:
            con.execute('BEGIN IMMEDIATE')
            link=con.execute('SELECT email FROM social_links WHERE provider=? AND subject=?',(provider,subject)).fetchone()
            if link and link['email']!=email: raise ValueError('account email changed')
            if not link:
                if con.execute('SELECT 1 FROM users WHERE email=?',(email,)).fetchone():
                    # Avoid automatic account linking. Existing users keep their original method.
                    raise ValueError('email already registered')
                salt=secrets.token_hex(16)
                con.execute('INSERT INTO users VALUES(?,?,?,?)',(email,name,salt,accounts.password_hash(secrets.token_urlsafe(48),salt)))
                con.execute('INSERT INTO social_links VALUES(?,?,?)',(provider,subject,email))
        accounts.login_session(handler,email,True)
        return redirect(handler,'/?account=success',(handler._account_cookie,flow_cookie()))
    except Exception:
        return redirect(handler,'/?account=failed',(flow_cookie(),))
