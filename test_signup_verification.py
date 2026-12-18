import json,io,tempfile,unittest,unittest.mock as mock,shutil,importlib.util
from pathlib import Path
# Never read or write the actual project's jobs/accounts directory.
SANDBOX=tempfile.TemporaryDirectory()
module_path=Path(SANDBOX.name)/'accounts.py'
shutil.copyfile(Path(__file__).resolve().with_name('accounts.py'),module_path)
spec=importlib.util.spec_from_file_location('isolated_clipify_accounts',module_path)
accounts=importlib.util.module_from_spec(spec)
spec.loader.exec_module(accounts)
unittest.addModuleCleanup(SANDBOX.cleanup)
class Handler:
    def __init__(self,data):
        b=json.dumps(data).encode()
        self.headers={'Content-Length':str(len(b)), 'Content-Type':'application/json'}
        self.rfile=io.BytesIO(b)
        self._account_cookie=None
    def reply(self, status, body): return status,body
class VerificationTests(unittest.TestCase):
    def test_signup_requires_single_use_verified_code(self):
        email='test@example.com'; password='example-test-password'
        payload={'email':email,'password':password,'name':'Test'}
        status,_=accounts.post(Handler(payload),'signup',True)
        self.assertEqual(status,400)
        self.assertIsNone(accounts.current_user(email))
        captured=[]
        with mock.patch.object(accounts,'mail_ready',return_value=True), mock.patch.object(accounts,'send_code',side_effect=lambda e,c,p:captured.append((e,c,p))):
            status,_=accounts.post(Handler({'email':email}),'signup-code',True)
        self.assertEqual(status,200)
        self.assertEqual(captured[0][2],'signup')
        code=captured[0][1]
        wrong='000000' if code!='000000' else '000001'
        self.assertEqual(accounts.post(Handler(dict(payload,code=wrong)),'signup',True)[0],400)
        h=Handler(dict(payload,code=code))
        self.assertEqual(accounts.post(h,'signup',True)[0],200)
        self.assertIn('; Secure',h._account_cookie)
        self.assertIn('HttpOnly',h._account_cookie)
        self.assertIsNotNone(accounts.current_user(email))
        self.assertEqual(accounts.post(Handler(dict(payload,code=code)),'signup',True)[0],400)
if __name__=='__main__': unittest.main()
