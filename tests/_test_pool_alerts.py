"""Pool alert banner: the conditions an operator must see without opening a page.

`/plus/alerts` summarises the pool into a short list, most severe first:

  error  restriction_hold    a realm stopped dispatching after an upstream
                             account restriction (all accounts on that device
                             are parked on purpose)
  error  realm_empty         every account of a realm is unusable
  warn   realm_degraded     a quarter or fewer of a realm is usable
  warn   models_unavailable models no account can serve right now

The endpoint is panel-only: it names realms, counts and model names, which
is the operator's business and not something an API key should read.

    python tests/_test_pool_alerts.py
"""
import email
import io
import json
import os
import sys
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

from _isolated_dirs import isolated_data_dirs  # noqa: E402  (its own data root)

_TMP = isolated_data_dirs("wb-pool-alerts-")

import wb_proxy  # noqa: E402



class DispatchRequest(wb_proxy.Handler):
    """A real Handler driven over an in-memory socket (loopback peer)."""

    def __init__(self, path, headers=None):
        self.path = path
        self.command = "GET"
        self.request_version = "HTTP/1.1"
        self.close_connection = True
        self.headers = email.message_from_string(
            "".join("%s: %s\r\n" % item for item in (headers or {}).items()))
        self.rfile = io.BytesIO(b"")
        self.wfile = io.BytesIO()
        self.status = None
        self.client_address = ("127.0.0.1", 0)

    def send_response(self, code, message=None):
        self.status = code

    def send_header(self, key, value):
        pass

    def end_headers(self):
        pass

    def log_message(self, fmt, *args):
        pass

    def dispatch(self):
        self.do_GET()
        raw = self.wfile.getvalue().decode("utf-8")
        try:
            payload = json.loads(raw) if raw else None
        except ValueError:
            payload = None
        return self.status, payload, raw


class FakeAccount(object):
    def __init__(self, uid, realm, free_models=("m-a",)):
        self.uid = uid
        self.realm = realm
        self.free_models = free_models
        self.model_caps = {}
        self.model_cooldowns = {}


class FakePool(object):
    """Accounts are usable only if their uid is in `ready`."""

    def __init__(self, accounts, ready):
        self.accounts = accounts
        self._ready = set(ready)

    def count_ready(self, realm=None, model=None, refresh=True, allowed=None):
        def knows(a):
            # Same list pool_readiness walks: an account that never heard of a
            # model cannot be ready for it.
            # A model in cooldown is known but not servable, which is the
            # real Account.ready(model=...) answer for it.
            if model is None or model in a.model_cooldowns:
                return model is None
            return model in a.free_models or model in a.model_caps
        return len([a for a in self.accounts
                    if (realm is None or a.realm == realm)
                    and knows(a) and a.uid in self._ready])


def codes(alerts):
    return [a["code"] for a in alerts]


class PoolAlertsTests(unittest.TestCase):
    def test_healthy_pool_has_no_alerts(self):
        pool = FakePool([FakeAccount("a", "intl"), FakeAccount("b", "intl")], {"a", "b"})
        with mock_pool(pool):
            self.assertEqual(wb_proxy.pool_alerts(pool), [])

    def test_restriction_hold_is_reported_first_and_as_error(self):
        pool = FakePool([FakeAccount("a", "intl")], set())
        with mock_pool(pool), mock_hold("intl", 600):
            alerts = wb_proxy.pool_alerts(pool)
        self.assertEqual(codes(alerts), ["restriction_hold", "realm_empty"])
        self.assertEqual(alerts[0]["level"], "error")
        self.assertEqual(alerts[0]["tab"], "accounts")
        self.assertIn("国际版", alerts[0]["message"])
        # 600s counted down by the time the message is built; a minute is
        # never rounded up into a promise it cannot keep.
        self.assertRegex(alerts[0]["message"], r"\d+ 分钟后恢复")

    def test_an_expired_hold_is_not_reported(self):
        with mock_hold("intl", -5):
            self.assertEqual(wb_proxy.pool_alerts(None), [])

    def test_every_account_unusable_is_an_error(self):
        pool = FakePool([FakeAccount("a", "cn"), FakeAccount("b", "cn")], set())
        alerts = wb_proxy.pool_alerts(pool)
        self.assertEqual(codes(alerts), ["realm_empty"])
        self.assertEqual(alerts[0]["level"], "error")
        self.assertIn("国内版 2 个账号", alerts[0]["message"])

    def test_a_quarter_usable_is_a_warning(self):
        pool = FakePool([FakeAccount(str(i), "intl") for i in range(4)], {"0"})
        alerts = wb_proxy.pool_alerts(pool)
        self.assertEqual(codes(alerts), ["realm_degraded"])
        self.assertEqual(alerts[0]["level"], "warn")
        self.assertIn("仅 1/4", alerts[0]["message"])

    def test_half_usable_is_still_quiet(self):
        pool = FakePool([FakeAccount(str(i), "intl") for i in range(2)], {"0"})
        self.assertEqual(wb_proxy.pool_alerts(pool), [])

    def test_a_model_nobody_can_serve_is_a_warning(self):
        # a lists m-dead but is parked; b is ready but does not serve it.
        a = FakeAccount("a", "intl", free_models=("m-dead",))
        b = FakeAccount("b", "intl", free_models=("m-live",))
        pool = FakePool([a, b], {"b"})
        alerts = wb_proxy.pool_alerts(pool)
        self.assertIn("models_unavailable", codes(alerts))
        self.assertEqual(alerts[-1]["level"], "warn")
        self.assertIn("m-dead", alerts[-1]["message"])

    def test_the_longest_list_names_only_five_models(self):
        models = tuple("m-%d" % i for i in range(8))
        # a is ready (so the realm is not empty) but lists models it does not
        # actually serve: nobody is ready for any of them.
        a = FakeAccount("a", "intl", models)
        a.free_models = ()
        a.model_cooldowns = {m: 1 for m in models}
        pool = FakePool([FakeAccount("b", "intl"), a], {"b", "a"})
        alerts = wb_proxy.pool_alerts(pool)
        dead = [a for a in alerts if a["code"] == "models_unavailable"][0]
        self.assertIn("8 个模型", dead["message"])
        self.assertIn("等", dead["message"])
        self.assertNotIn("m-7", dead["message"])

    def test_no_pool_reports_only_holds(self):
        with mock_hold("cn", 120):
            self.assertEqual(codes(wb_proxy.pool_alerts(None)), ["restriction_hold"])


class _Context(object):
    def __init__(self, **kw):
        self.kw = kw
        self._old = {}

    def __enter__(self):
        for name, value in self.kw.items():
            self._old[name] = getattr(wb_proxy, name)
            setattr(wb_proxy, name, value)
        return self

    def __exit__(self, *exc):
        for name, value in self._old.items():
            setattr(wb_proxy, name, value)


def mock_pool(pool):
    return _Context(POOL=pool)


def mock_hold(realm, seconds):
    return _Context(_RESTRICTION_HOLD={realm: time.time() + seconds})


class AlertsRouteTests(unittest.TestCase):
    def test_an_anonymous_caller_is_refused(self):
        status, payload, _ = DispatchRequest("/plus/alerts").dispatch()
        self.assertEqual(status, 401)
        self.assertEqual(list(payload), ["error"])

    def test_an_api_key_alone_is_refused(self):
        status, payload, _ = DispatchRequest(
            "/plus/alerts", {"Authorization": "Bearer nope"}).dispatch()
        self.assertEqual(status, 401)

    def test_a_panel_session_gets_the_list(self):
        token = wb_proxy.PANEL.create()
        try:
            status, payload, _ = DispatchRequest(
                "/plus/alerts", {"X-Panel-Token": token}).dispatch()
        finally:
            wb_proxy.PANEL.revoke(token)
        self.assertEqual(status, 200)
        self.assertEqual(sorted(payload), ["alerts", "ok"])
        for alert in payload["alerts"]:
            self.assertEqual(sorted(alert), ["code", "level", "message", "tab"])


class MessageIsJsonSafeTests(unittest.TestCase):
    def test_every_alert_survives_a_json_round_trip(self):
        pool = FakePool([FakeAccount("a", "cn")], set())
        with mock_hold("intl", 90):
            for alert in wb_proxy.pool_alerts(pool):
                self.assertEqual(json.loads(json.dumps(alert)), alert)


if __name__ == "__main__":
    unittest.main(verbosity=2)
