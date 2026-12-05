from types import SimpleNamespace

from django.test import SimpleTestCase
from django.utils import timezone

from paper_trading.models import PaperPosition
from trade_execution.bridge import FIELD_MAP, intent_from_paper_position


class BridgeFieldMapTests(SimpleTestCase):
    def test_field_map_names_exist_on_paper_position(self):
        names = {f.name for f in PaperPosition._meta.get_fields()}
        for key, attr in FIELD_MAP.items():
            self.assertIn(attr, names, f"FIELD_MAP[{key!r}] points at a field PaperPosition does not have")

    def test_default_map_builds_an_intent(self):
        position = SimpleNamespace(
            pk=3, instrument=SimpleNamespace(symbol="aapl", market="stocks"), side="long", units=12.0,
            planned_entry=190.5, stop_loss=185.0, take_profit=201.0, created_at=timezone.now(), user=None)
        intent = intent_from_paper_position(position)
        self.assertEqual((intent.symbol, intent.side, intent.qty, intent.paper_position_id), ("AAPL", "buy", 12, 3))