from django.test import TestCase

# Create your tests here.
import json
from datetime import datetime, timedelta, timezone
from .test_decision_helpers import LAST_CANDLE, NOW, make_evidence
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase, override_settings

from market_data.models import Instrument
from technical_analysis.tests import MOCK_ONLY

from .decision import decide
from .models import Decision
from .risk import assess_risk



def make_evidence(direction="bullish", **overrides):
    bull = direction == "bullish"
    d = direction
    biases = [{"timeframe": t, "bias": d, "score": 1.0, "data_type": "historical", "source": "kraken"}
              for t in ("1d", "4h", "1h", "15m")]
    evidence = {
        "instrument": "EURUSD", "market": "forex", "trade_timeframe": "1h", "feed": "live",
        "mtf": {"timeframes": biases, "overall": {
            "bias": d, "score": 1.0, "alignment": f"aligned_{d}", "agreement_ratio": 1.0,
            "relationship": "lower_confirms_higher", "conflicts": [], "summary": "all agree"}},
        "analysis": {
            "meta": {"candles": 300, "last_timestamp": LAST_CANDLE,
                     "data_type": "historical", "source": "kraken"},
            "indicators": {"close": 100.0, "atr_14": 1.0, "rsi_14": 55.0},
            "signals": {"trend": d, "macd_state": d, "adx_state": "trending"},
            "volatility": {"regime": "normal"},
            "volume": {"available": True, "state": "normal", "price_vs_obv": "confirming"},
        },
        "structure": {
            "trend": d, "last_event": None,
            "last_swing_low": {"price": 98.0, "time": "x"} if bull else None,
            "last_swing_high": None if bull else {"price": 102.0, "time": "y"},
            "support_resistance": {"nearest_support": None, "nearest_resistance": None},
        },
    }
    for key, value in overrides.items():
        evidence[key] = value
    return evidence


class DecisionTests(SimpleTestCase):
    def test_clean_bullish_setup_gives_buy(self):
        result = decide(make_evidence("bullish"), now=NOW)
        self.assertEqual(result["action"], "BUY")
        plan = result["trade_plan"]
        self.assertEqual((plan["entry"], plan["stop_loss"], plan["take_profit"], plan["risk_reward"]),
                         (100.0, 97.75, 104.5, 2.0))
        self.assertEqual(plan["stop_basis"], "swing")
        self.assertEqual(result["evidence"]["score"], 1.0)
        self.assertEqual(result["evidence"]["label"], "high")

    def test_bearish_mirror_gives_sell(self):
        result = decide(make_evidence("bearish"), now=NOW)
        self.assertEqual(result["action"], "SELL")
        plan = result["trade_plan"]
        self.assertEqual((plan["stop_loss"], plan["take_profit"]), (102.25, 95.5))

    def test_sample_data_blocks(self):
        evidence = make_evidence()
        evidence["analysis"]["meta"]["data_type"] = "sample"
        result = decide(evidence, now=NOW)
        self.assertEqual(result["action"], "NO TRADE")
        self.assertTrue(any("Sample" in b for b in result["blockers"]))
        self.assertIsNone(result["trade_plan"])

    def test_stale_data_blocks(self):
        result = decide(make_evidence(), now=NOW + timedelta(hours=10))
        self.assertEqual(result["action"], "NO TRADE")
        self.assertTrue(any("stale" in b for b in result["blockers"]))

    def test_neutral_bias_is_no_trade(self):
        evidence = make_evidence()
        evidence["mtf"]["overall"]["bias"] = "neutral"
        self.assertEqual(decide(evidence, now=NOW)["action"], "NO TRADE")

    def test_missing_atr_blocks(self):
        evidence = make_evidence()
        evidence["analysis"]["indicators"]["atr_14"] = None
        self.assertEqual(decide(evidence, now=NOW)["action"], "NO TRADE")

    def test_opposing_lower_timeframes_hold(self):
        evidence = make_evidence()
        evidence["mtf"]["overall"]["relationship"] = "lower_opposes_higher"
        result = decide(evidence, now=NOW)
        self.assertEqual(result["action"], "HOLD")
        self.assertIsNone(result["trade_plan"])
        self.assertTrue(result["held_back_by"])

    def test_low_score_holds(self):
        evidence = make_evidence()
        evidence["analysis"]["signals"] = {"trend": "bearish", "macd_state": "bearish", "adx_state": "ranging"}
        evidence["structure"]["trend"] = None
        result = decide(evidence, now=NOW)
        self.assertEqual(result["action"], "HOLD")
        self.assertLess(result["evidence"]["score"], 0.70)

    def test_poor_reward_to_risk_holds(self):
        evidence = make_evidence()
        evidence["structure"]["support_resistance"]["nearest_resistance"] = {"level": 100.5, "touches": 3}
        result = decide(evidence, now=NOW)
        self.assertEqual(result["action"], "HOLD")
        self.assertTrue(any("Reward-to-risk" in h for h in result["held_back_by"]))

    def test_overbought_rsi_fails_momentum_but_can_still_buy(self):
        evidence = make_evidence()
        evidence["analysis"]["indicators"]["rsi_14"] = 75.0
        result = decide(evidence, now=NOW)
        momentum = next(c for c in result["checklist"] if c["name"] == "momentum")
        self.assertEqual(momentum["result"], "fail")
        self.assertEqual(result["action"], "BUY")  # score is about 0.87, still above the minimum

    def test_unavailable_volume_is_not_assessed(self):
        evidence = make_evidence()
        evidence["analysis"]["volume"] = {"available": False}
        result = decide(evidence, now=NOW)
        self.assertNotIn("volume", [c["name"] for c in result["checklist"]])
        self.assertTrue(any("volume" in n for n in result["not_assessed"]))
        self.assertEqual(result["evidence"]["score"], 1.0)

    def test_decision_is_json_serialisable(self):
        json.dumps(decide(make_evidence(), now=NOW))

    def test_risk_stub_never_authorises_execution(self):
        decision = decide(make_evidence(), now=NOW)
        user = type("U", (), {"risk_profile": "moderate"})()
        risk = assess_risk(decision, user)
        self.assertFalse(risk["execution_authorized"])
        self.assertEqual(risk["max_risk_per_trade_pct"], 1.0)
        self.assertAlmostEqual(risk["stop_distance_pct"], 2.25)


@override_settings(MARKET_DATA=MOCK_ONLY)
class CentralAiApiTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_user(
            "tester", "tester@example.com", "a-long-test-password-1"
        )
        Instrument.objects.create(symbol="EURUSD", name="Euro / US Dollar", market="forex")

    def post(self, data):
        return self.client.post("/api/central-ai/decide/", data, content_type="application/json")

    def test_requires_login(self):
        self.assertEqual(self.post({"symbol": "EURUSD"}).status_code, 403)

    def test_sample_data_gives_no_trade_and_is_recorded(self):
        self.client.force_login(self.user)
        response = self.post({"symbol": "EURUSD", "trade_timeframe": "1h"})
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["action"], "NO TRADE")
        self.assertTrue(any("Sample" in b for b in body["blockers"]))
        self.assertFalse(body["risk"]["execution_authorized"])
        self.assertEqual(Decision.objects.filter(user=self.user).count(), 1)

    def test_unknown_symbol_and_bad_timeframe(self):
        self.client.force_login(self.user)
        self.assertEqual(self.post({"symbol": "NOPE"}).status_code, 404)
        self.assertEqual(self.post({"symbol": "EURUSD", "trade_timeframe": "7m"}).status_code, 400)

    def test_history_and_detail(self):
        self.client.force_login(self.user)
        self.post({"symbol": "EURUSD"})
        listing = self.client.get("/api/central-ai/decisions/?symbol=EURUSD").json()
        self.assertEqual(len(listing["decisions"]), 1)
        detail = self.client.get(f"/api/central-ai/decisions/{listing['decisions'][0]['id']}/")
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.json()["action"], "NO TRADE")