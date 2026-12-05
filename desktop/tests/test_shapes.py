import unittest

from qtx_desktop.shapes import (cell_text, extract_rows, pretty_json, reply_text,
                                shape_connections, to_table)


class ShapesTests(unittest.TestCase):
    def test_extract_rows_from_plain_list(self):
        rows, cols = extract_rows([{"a": 1, "b": 2}, {"a": 3}])
        self.assertEqual((len(rows), cols), (2, ["a", "b"]))

    def test_extract_rows_uses_results_key(self):
        rows, _ = extract_rows({"count": 1, "results": [{"id": 1}]})
        self.assertEqual(rows, [{"id": 1}])

    def test_extract_rows_finds_single_nested_list(self):
        rows, _ = extract_rows({"meta": "x", "signals": [{"id": 1}, {"id": 2}]})
        self.assertEqual(len(rows), 2)

    def test_extract_rows_returns_nothing_without_a_list(self):
        self.assertEqual(extract_rows({"a": 1}), ([], []))

    def test_columns_are_scalar_only_and_capped(self):
        row = {f"k{i}": i for i in range(15)}
        row["nested"] = {"x": 1}
        _, cols = extract_rows([row])
        self.assertEqual(len(cols), 12)
        self.assertNotIn("nested", cols)

    def test_cell_text_formats(self):
        self.assertEqual(cell_text(None), "")
        self.assertEqual(cell_text(True), "yes")
        self.assertEqual(cell_text(0.123456789), "0.123457")
        self.assertEqual(len(cell_text("x" * 300)), 200)

    def test_pretty_json_is_truncated(self):
        self.assertTrue(pretty_json({"a": "x" * 30000}).endswith("(truncated)"))

    def test_to_table_turns_a_dict_into_field_value_rows(self):
        rows, cols = to_table({"status": "ok", "n": 3})
        self.assertEqual(cols, ["field", "value"])
        self.assertEqual(rows[0], {"field": "status", "value": "ok"})

    def test_to_table_keeps_lists_as_rows(self):
        rows, cols = to_table([{"id": 1}])
        self.assertEqual((rows, cols), ([{"id": 1}], ["id"]))

    def test_to_table_handles_scalars(self):
        self.assertEqual(to_table(5), ([], []))

    def test_shape_connections_maps_fields(self):
        data = {"results": [{"id": 3, "label": "demo", "mode": "read_only", "last_synced": "t",
                             "last_error": "", "drift": [{"symbol": "TSLA"}],
                             "account": {"status": "ACTIVE", "equity": 100.0, "buying_power": 200.0}}]}
        row = shape_connections(data)[0]
        self.assertEqual((row["id"], row["status"], row["equity"], row["drift"]), (3, "ACTIVE", 100.0, 1))

    def test_shape_connections_tolerates_missing_keys(self):
        self.assertEqual(shape_connections({}), [])
        self.assertEqual(shape_connections({"results": [{}]})[0]["drift"], 0)

    def test_reply_text_prefers_known_keys(self):
        self.assertEqual(reply_text({"reply": "Hello", "x": 1}), "Hello")

    def test_reply_text_falls_back_to_json(self):
        self.assertIn('"x": 1', reply_text({"x": 1}))