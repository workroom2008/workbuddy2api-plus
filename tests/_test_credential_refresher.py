import threading, time, unittest
import wb_accounts

class FakeAccount:
    def __init__(self, uid, expires_in, refresh_token="rt", is_api_key=False, enabled=True, ok=True):
        self.uid=uid; self.enabled=enabled; self.is_api_key=is_api_key
        self.refresh_token=refresh_token; self.access_token="at"
        self.expires_at=time.time()+expires_in; self.ok=ok; self.calls=0; self.last_error=""
    def refresh(self):
        self.calls+=1
        if self.ok: self.expires_at=time.time()+86400
        else: self.last_error="boom"
        return self.ok

class FakePool:
    def __init__(self, accounts): self.accounts=accounts; self._lock=threading.Lock(); self.dir="/tmp"

class CredentialRefresherTest(unittest.TestCase):
    def test_refreshes_due_only(self):
        due=FakeAccount("due00001",3600); fresh=FakeAccount("fresh001",86400*3)
        key=FakeAccount("key00001",60,is_api_key=True); nrt=FakeAccount("nrt00001",60,refresh_token="")
        off=FakeAccount("off00001",60,enabled=False); expired=FakeAccount("exp00001",-60)
        r=wb_accounts.CredentialRefresher(FakePool([due,fresh,key,nrt,off,expired]))
        out=r.refresh_due()
        self.assertEqual(sorted(out),["due00001","exp00001"])
        self.assertEqual((fresh.calls,key.calls,nrt.calls,off.calls),(0,0,0,0))
    def test_ambiguous_retries_on_backoff_not_parked(self):
        bad=FakeAccount("amb00001",60,ok=False)
        now=time.time()
        bad._refresh_ambiguous_until=now+900
        bad._refresh_backoff_until=now+10
        r=wb_accounts.CredentialRefresher(FakePool([bad]))
        self.assertEqual(r.refresh_due(now=now),[])
        self.assertNotIn("amb00001",r._parked)
        # not due before backoff elapses
        self.assertEqual(r.refresh_due(now=now+5),[]); self.assertEqual(bad.calls,1)
        # due after backoff; success clears grace state
        bad.ok=True
        self.assertEqual(r.refresh_due(now=now+11),["amb00001"])
        self.assertEqual(r._grace_retries,{})
    def test_ambiguous_grace_exhausted_parks(self):
        bad=FakeAccount("amb00002",60,ok=False)
        now=time.time()
        bad._refresh_ambiguous_until=now+900
        bad._refresh_backoff_until=now+10
        r=wb_accounts.CredentialRefresher(FakePool([bad]))
        r.refresh_due(now=now)
        # next failure would retry past the anchored deadline -> park 1h
        bad._refresh_ambiguous_until=now+1800
        bad._refresh_backoff_until=now+1000
        self.assertEqual(r.refresh_due(now=now+11),[])
        self.assertIn("amb00002",r._parked)
        self.assertEqual(r._grace_retries,{})
    def test_failure_parked(self):
        bad=FakeAccount("bad00001",60,ok=False)
        r=wb_accounts.CredentialRefresher(FakePool([bad]))
        self.assertEqual(r.refresh_due(),[]); self.assertEqual(r.refresh_due(),[])
        self.assertEqual(bad.calls,1)

if __name__=="__main__": unittest.main()
