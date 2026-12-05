from django.test import TestCase

# Create your tests here.
import time
import uuid
from datetime import timedelta
from types import SimpleNamespace
from unittest import mock

import pyotp
import requests
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from accounts import two_factor, vault
from accounts.models import StoredSecret
from trade_execution import gates, service
from trade_execution.alpaca import PAPER_BASE, AlpacaPaperClient, BrokerError, BrokerTimeout
from trade_execution.bridge import intent_from_paper_position
from trade_execution.gates import OrderIntent
from trade_execution.models import BrokerConnection, BrokerOrder

User = get_user_model()
PASSWORD = "correct-horse-battery-1"
ON = {**settings.BROKERS, "ORDERS_ENABLED": True}
OFF = {**settings.BROKERS, "ORDERS_ENABLED": False}
PHRASE = settings.BROKERS["ENABLE_PHRASE"]
JSON = "application/json"


def make_user(name="trader"):
    return User.objects.create_user(username=name, email=f"{name}@example.com", password=PASSWORD)


def enable_2fa(user):
    t0 = time.time() - 120
    secret = two_factor.begin_setup(user)["secret"]
    two_factor.confirm_setup(user, pyotp.TOTP(secret).at(int(t0)), now=t0)
    return secret


def make_intent(**kw):
    base = dict(symbol="AAPL", side="buy", qty=5, entry_hint=100.0, stop=98.0, target=104.0,
                source="ticket", created_at=timezone.now())
    base.update(kw)
    return OrderIntent(**base)


def add_order(conn, symbol, status="accepted"):
    return BrokerOrder.objects.create(
        connection=conn, client_order_id=f"qtx-test-{uuid.uuid4().hex[:16]}", symbol=symbol, qty=1,
        entry_hint=100.0, stop_price=98.0, target_price=104.0, status=status)


class FakeResponse:
    def __init__(self, status=200, data=None):
        self.status_code, self._data = status, data
        self.content = b"x" if data is not None else b""
        self.text = str(data)

    def json(self):
        return self._data


class FakeSession:
    def __init__(self, response=None, exc=None):
        self.calls, self.response, self.exc = [], response or FakeResponse(200, {}), exc

    def request(self, method, url, **kw):
        self.calls.append((method, url, kw))
        if self.exc:
            raise self.exc
        return self.response


class FakeBroker:
    def __init__(self):
        self.account_data = {"status": "ACTIVE", "equity": "100000", "cash": "100000",
                             "buying_power": "200000", "trading_blocked": False, "account_blocked": False}
        self.positions_data, self.orders_data, self.submitted = [], [], []
        self.cancelled, self.submit_error = 0, None

    def account(self):
        return self.account_data

    def positions(self):
        return self.positions_data

    def orders(self, status="all", limit=100):
        return self.orders_data

    def submit_bracket(self, intent, client_order_id):
        if self.submit_error:
            raise self.submit_error
        self.submitted.append((intent, client_order_id))
        return {"id": "ord-1", "client_order_id": client_order_id, "status": "accepted", "filled_qty": "0"}

    def cancel_all(self):
        self.cancelled += 1
        return []


class AlpacaClientTests(SimpleTestCase):
    def test_account_uses_paper_url_and_headers(self):
        session = FakeSession(FakeResponse(200, {"status": "ACTIVE"}))
        AlpacaPaperClient("KID", "SEC", session=session).account()
        method, url, kw = session.calls[0]
        self.assertEqual((method, url), ("GET", PAPER_BASE + "/v2/account"))
        self.assertEqual(kw["headers"]["APCA-API-KEY-ID"], "KID")
        self.assertEqual(kw["headers"]["APCA-API-SECRET-KEY"], "SEC")

    def test_refuses_non_paper_base_url(self):
        with self.assertRaises(BrokerError):
            AlpacaPaperClient("a", "b", base_url="https://api.alpaca.markets")

    def test_bracket_payload_shape(self):
        session = FakeSession(FakeResponse(200, {"id": "x"}))
        AlpacaPaperClient("a", "b", session=session).submit_bracket(make_intent(target=104.567), "qtx-1")
        payload = session.calls[0][2]["json"]
        self.assertEqual(payload["order_class"], "bracket")
        self.assertEqual(payload["qty"], "5")
        self.assertEqual(payload["side"], "buy")
        self.assertEqual(payload["time_in_force"], settings.BROKERS.get("TIME_IN_FORCE", "gtc"))
        self.assertEqual(payload["take_profit"], {"limit_price": "104.57"})
        self.assertEqual(payload["stop_loss"], {"stop_price": "98.00"})
        self.assertEqual(payload["client_order_id"], "qtx-1")

    def test_http_error_maps_to_broker_error(self):
        session = FakeSession(FakeResponse(403, {"message": "insufficient buying power"}))
        with self.assertRaises(BrokerError) as ctx:
            AlpacaPaperClient("a", "b", session=session).account()
        self.assertEqual(ctx.exception.status, 403)
        self.assertIn("insufficient", str(ctx.exception))

    def test_timeout_is_not_retried(self):
        session = FakeSession(exc=requests.Timeout())
        with self.assertRaises(BrokerTimeout):
            AlpacaPaperClient("a", "b", session=session).submit_bracket(make_intent(), "qtx-1")
        self.assertEqual(len(session.calls), 1)

    def test_unreachable_maps_to_broker_error(self):
        session = FakeSession(exc=requests.ConnectionError())
        with self.assertRaises(BrokerError):
            AlpacaPaperClient("a", "b", session=session).account()


@override_settings(BROKERS=ON)
class GateTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.conn = BrokerConnection.objects.create(user=self.user, label="t", mode=BrokerConnection.MODE_PAPER)
        patcher = mock.patch("trade_execution.gates.kill_switch_engaged", return_value=False)
        patcher.start()
        self.addCleanup(patcher.stop)

    def fails(self, **kw):
        return gates.check_gates(self.conn, make_intent(**kw))

    def has(self, fails, text):
        return any(text in f for f in fails)

    def test_valid_order_passes(self):
        self.assertEqual(self.fails(), [])

    def test_orders_switched_off(self):
        with override_settings(BROKERS=OFF):
            self.assertTrue(self.has(self.fails(), "switched off"))

    def test_read_only_connection_blocked(self):
        self.conn.mode = BrokerConnection.MODE_READ_ONLY
        self.assertTrue(self.has(self.fails(), "read-only"))

    def test_kill_switch_blocks(self):
        with mock.patch("trade_execution.gates.kill_switch_engaged", return_value=True):
            self.assertTrue(self.has(self.fails(), "kill switch"))

    def test_short_side_blocked(self):
        self.assertTrue(self.has(self.fails(side="sell"), "Only long"))

    def test_quantity_limits(self):
        self.assertTrue(self.has(self.fails(qty=500), "Quantity"))
        self.assertTrue(self.has(self.fails(qty=0), "Quantity"))

    def test_price_order_enforced(self):
        self.assertTrue(self.has(self.fails(stop=101.0), "stop < entry < target"))

    def test_wide_stop_blocked(self):
        self.assertTrue(self.has(self.fails(stop=85.0, target=140.0), "wider than"))

    def test_low_reward_to_risk_blocked(self):
        self.assertTrue(self.has(self.fails(target=101.0), "Reward-to-risk"))

    def test_notional_cap(self):
        self.assertTrue(self.has(self.fails(qty=50), "Order value"))

    def test_risk_cap(self):
        fails = self.fails(qty=14, entry_hint=50.0, stop=47.0, target=56.0)
        self.assertTrue(self.has(fails, "Risk at the stop"))
        self.assertFalse(self.has(fails, "Order value"))

    def test_stale_plan_blocked(self):
        self.assertTrue(self.has(self.fails(created_at=timezone.now() - timedelta(minutes=300)), "older than"))

    def test_daily_limit(self):
        for sym in ("MSFT", "NVDA", "AMZN", "META", "GOOG"):
            add_order(self.conn, sym)
        self.assertTrue(self.has(self.fails(), "Daily order limit"))

    def test_duplicate_open_order_blocked(self):
        add_order(self.conn, "AAPL", "accepted")
        self.assertTrue(self.has(self.fails(), "already open"))


@override_settings(BROKERS=ON)
class ServiceTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = make_user()
        self.fake = FakeBroker()
        for target in ("trade_execution.service.build_client",):
            patcher = mock.patch(target, return_value=self.fake)
            patcher.start()
            self.addCleanup(patcher.stop)
        kill = mock.patch("trade_execution.gates.kill_switch_engaged", return_value=False)
        kill.start()
        self.addCleanup(kill.stop)

    def make_conn(self, mode=BrokerConnection.MODE_READ_ONLY):
        conn = service.create_connection(self.user, "demo", "KEYID1234567", "SECRET1234567890")
        if mode != BrokerConnection.MODE_READ_ONLY:
            BrokerConnection.objects.filter(pk=conn.pk).update(mode=mode)
            conn.refresh_from_db()
        return conn

    def test_create_connection_stores_encrypted_secrets(self):
        conn = self.make_conn()
        self.assertEqual(conn.account["equity"], 100000.0)
        self.assertEqual(conn.mode, BrokerConnection.MODE_READ_ONLY)
        self.assertEqual(vault.get_secret(self.user, conn.key_secret_name), "KEYID1234567")
        self.assertEqual(StoredSecret.objects.filter(user=self.user).count(), 2)
        for row in StoredSecret.objects.all():
            self.assertNotIn("SECRET1234567890", row.ciphertext)

    def test_bad_credentials_store_nothing(self):
        self.fake.account = mock.Mock(side_effect=BrokerError("forbidden", 401))
        with self.assertRaises(service.ExecutionError):
            service.create_connection(self.user, "demo", "KEYID1234567", "SECRET1234567890")
        self.assertEqual(BrokerConnection.objects.count(), 0)
        self.assertEqual(StoredSecret.objects.count(), 0)

    def test_set_mode_blocked_when_orders_switched_off(self):
        conn = self.make_conn()
        with override_settings(BROKERS=OFF):
            with self.assertRaises(service.ExecutionError):
                service.set_mode(self.user, conn, "paper_orders", "123456", PHRASE)

    def test_set_mode_needs_phrase_2fa_and_valid_code(self):
        conn = self.make_conn()
        with self.assertRaises(service.ExecutionError):
            service.set_mode(self.user, conn, "paper_orders", "123456", "wrong phrase")
        with self.assertRaises(service.ExecutionError):  # no 2FA set up yet
            service.set_mode(self.user, conn, "paper_orders", "123456", PHRASE)
        secret = enable_2fa(self.user)
        with self.assertRaises(service.ExecutionError):
            service.set_mode(self.user, conn, "paper_orders", "000000", PHRASE)
        service.set_mode(self.user, conn, "paper_orders", pyotp.TOTP(secret).now(), PHRASE)
        conn.refresh_from_db()
        self.assertEqual(conn.mode, BrokerConnection.MODE_PAPER)

    def test_back_to_read_only_needs_nothing(self):
        conn = self.make_conn(BrokerConnection.MODE_PAPER)
        service.set_mode(self.user, conn, "read_only")
        conn.refresh_from_db()
        self.assertEqual(conn.mode, BrokerConnection.MODE_READ_ONLY)

    def test_submit_success(self):
        conn = self.make_conn(BrokerConnection.MODE_PAPER)
        order = service.submit_order(self.user, conn, make_intent(), confirm=True)
        self.assertEqual(order.status, "accepted")
        self.assertTrue(order.client_order_id.startswith("qtx-"))
        self.assertEqual(len(self.fake.submitted), 1)
        self.assertEqual(self.fake.submitted[0][1], order.client_order_id)

    def test_submit_requires_explicit_confirm(self):
        conn = self.make_conn(BrokerConnection.MODE_PAPER)
        with self.assertRaises(service.ExecutionError):
            service.submit_order(self.user, conn, make_intent(), confirm=False)
        self.assertEqual(self.fake.submitted, [])

    def test_submit_blocked_by_gates_creates_no_order(self):
        conn = self.make_conn()  # read-only
        with self.assertRaises(service.GateRejected) as ctx:
            service.submit_order(self.user, conn, make_intent(), confirm=True)
        self.assertTrue(ctx.exception.reasons)
        self.assertEqual(BrokerOrder.objects.count(), 0)

    def test_broker_rejection_is_recorded(self):
        conn = self.make_conn(BrokerConnection.MODE_PAPER)
        self.fake.submit_error = BrokerError("asset is not tradable", 422)
        order = service.submit_order(self.user, conn, make_intent(), confirm=True)
        self.assertEqual(order.status, "rejected")
        self.assertIn("not tradable", order.error)

    def test_timeout_marks_unknown_and_is_not_retried(self):
        conn = self.make_conn(BrokerConnection.MODE_PAPER)
        self.fake.submit_error = BrokerTimeout("slow")
        order = service.submit_order(self.user, conn, make_intent(), confirm=True)
        self.assertEqual(order.status, "unknown")
        self.assertEqual(BrokerOrder.objects.count(), 1)

    def test_insufficient_buying_power_blocked(self):
        conn = self.make_conn(BrokerConnection.MODE_PAPER)
        self.fake.account_data["buying_power"] = "10"
        with self.assertRaises(service.GateRejected):
            service.submit_order(self.user, conn, make_intent(), confirm=True)
        self.assertEqual(BrokerOrder.objects.count(), 0)

    def test_sync_updates_fill_and_slippage(self):
        conn = self.make_conn(BrokerConnection.MODE_PAPER)
        order = service.submit_order(self.user, conn, make_intent(), confirm=True)
        self.fake.orders_data = [{"client_order_id": order.client_order_id, "id": "ord-1", "status": "filled",
                                  "filled_qty": "5", "filled_avg_price": "100.50",
                                  "legs": [{"id": "l1", "type": "limit", "status": "new"}]}]
        result = service.sync_connection(conn)
        order.refresh_from_db()
        self.assertTrue(result["ok"])
        self.assertEqual(order.status, "filled")
        self.assertEqual(order.filled_qty, 5.0)
        self.assertAlmostEqual(order.slippage_pct, 0.5)
        self.assertEqual(order.raw["legs"][0]["status"], "new")

    def test_sync_flags_positions_we_did_not_open(self):
        conn = self.make_conn(BrokerConnection.MODE_PAPER)
        order = service.submit_order(self.user, conn, make_intent(), confirm=True)
        self.fake.orders_data = [{"client_order_id": order.client_order_id, "status": "filled",
                                  "filled_qty": "5", "filled_avg_price": "100"}]
        self.fake.positions_data = [{"symbol": "AAPL", "qty": "5"}, {"symbol": "TSLA", "qty": "3"}]
        service.sync_connection(conn)
        conn.refresh_from_db()
        self.assertEqual(conn.drift, [{"symbol": "TSLA", "qty": 3.0}])

    def test_sync_marks_stale_unknown_order_not_found(self):
        conn = self.make_conn()
        order = add_order(conn, "AAPL", "unknown")
        BrokerOrder.objects.filter(pk=order.pk).update(created_at=timezone.now() - timedelta(minutes=20))
        service.sync_connection(conn)
        order.refresh_from_db()
        self.assertEqual(order.status, "not_found")

    def test_sync_records_broker_failure(self):
        conn = self.make_conn()
        self.fake.account = mock.Mock(side_effect=BrokerError("down"))
        result = service.sync_connection(conn)
        conn.refresh_from_db()
        self.assertFalse(result["ok"])
        self.assertIn("down", conn.last_error)

    def test_cancel_open_calls_broker(self):
        conn = self.make_conn(BrokerConnection.MODE_PAPER)
        service.cancel_open(self.user, conn)
        self.assertEqual(self.fake.cancelled, 1)

    def test_remove_connection_deletes_secrets(self):
        conn = self.make_conn()
        service.remove_connection(self.user, conn)
        self.assertEqual(StoredSecret.objects.count(), 0)
        self.assertEqual(BrokerConnection.objects.count(), 0)


@override_settings(BROKERS=ON)
class ApiTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = make_user()
        self.fake = FakeBroker()
        for target, value in (("trade_execution.service.build_client", self.fake),):
            patcher = mock.patch(target, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)
        kill = mock.patch("trade_execution.gates.kill_switch_engaged", return_value=False)
        kill.start()
        self.addCleanup(kill.stop)
        self.client.force_login(self.user)

    def create(self):
        return self.client.post("/api/execution/connections/",
                                {"label": "demo", "key_id": "KEYID1234567", "secret_key": "SECRET1234567890"},
                                content_type=JSON)

    def ticket(self):
        return {"confirm": True, "ticket": {"symbol": "AAPL", "qty": "5", "entry": "100", "stop": "98",
                                            "target": "104"}}

    def test_requires_login(self):
        resp = Client().get("/api/execution/connections/")
        self.assertIn(resp.status_code, (401, 403))

    def test_create_never_returns_secrets(self):
        resp = self.create()
        self.assertEqual(resp.status_code, 201)
        self.assertNotIn("SECRET1234567890", resp.content.decode())
        self.assertEqual(resp.json()["mode"], "read_only")

    def test_order_blocked_in_read_only_returns_reasons(self):
        pk = self.create().json()["id"]
        resp = self.client.post(f"/api/execution/connections/{pk}/orders/", self.ticket(), content_type=JSON)
        self.assertEqual(resp.status_code, 400)
        self.assertTrue(resp.json()["reasons"])

    def test_order_succeeds_in_paper_mode(self):
        pk = self.create().json()["id"]
        BrokerConnection.objects.filter(pk=pk).update(mode=BrokerConnection.MODE_PAPER)
        resp = self.client.post(f"/api/execution/connections/{pk}/orders/", self.ticket(), content_type=JSON)
        self.assertEqual(resp.status_code, 201)
        self.assertEqual(resp.json()["status"], "accepted")

    def test_other_users_connection_is_404(self):
        pk = self.create().json()["id"]
        other = Client()
        other.force_login(make_user("someone"))
        self.assertEqual(other.get(f"/api/execution/connections/{pk}/snapshot/").status_code, 404)


class BridgeTests(SimpleTestCase):
    FIELDS = {"instrument": "instrument", "direction": "direction", "size": "size", "entry": "entry",
              "stop": "stop", "target": "target", "created": "created", "owner": "user"}

    def position(self, market="stocks"):
        return SimpleNamespace(pk=7, instrument=SimpleNamespace(symbol="aapl", market=market),
                               direction="long", size=12.0, entry=190.5, stop=185.0, target=201.0,
                               created=timezone.now())

    def test_intent_mapping(self):
        with mock.patch.dict("trade_execution.bridge.FIELD_MAP", self.FIELDS):
            intent = intent_from_paper_position(self.position(), qty=5)
        self.assertEqual((intent.symbol, intent.side, intent.qty), ("AAPL", "buy", 5))
        self.assertEqual(intent.paper_position_id, 7)

    def test_non_stock_rejected(self):
        with mock.patch.dict("trade_execution.bridge.FIELD_MAP", self.FIELDS):
            with self.assertRaises(service.ExecutionError):
                intent_from_paper_position(self.position(market="forex"))


class PageTests(TestCase):
    def test_page_renders_for_logged_in_user(self):
        self.client.force_login(make_user())
        self.assertEqual(self.client.get("/execution/").status_code, 200)