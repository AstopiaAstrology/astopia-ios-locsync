import unittest
from unittest.mock import Mock

from iosloc.sheet import Row, SheetClient


class SheetClientTests(unittest.TestCase):
    def setUp(self):
        self.client = SheetClient.__new__(SheetClient)
        self.client.sid = "sheet-id"
        self.client.api = Mock()
        self.client.api.get.return_value.execute.return_value = {
            "sheets": [
                {"properties": {
                    "title": "ios_en",
                    "sheetId": 4,
                    "gridProperties": {"rowCount": 1, "columnCount": 2},
                }},
                {"properties": {"title": "Sheet1", "sheetId": 7}},
            ],
        }

    def test_read_rows_uses_two_columns_and_preserves_text(self):
        values = self.client.api.values.return_value
        values.get.return_value.execute.return_value = {
            "values": [["key", "value"], ["hello", "Hi %@\n"], [], ["empty"]],
        }

        self.assertEqual(self.client.read_rows("ios_en"), [Row("hello", "Hi %@\n"), Row("empty")])
        values.get.assert_called_once_with(
            spreadsheetId="sheet-id",
            range="'ios_en'!A:B",
            valueRenderOption="UNFORMATTED_VALUE",
        )

    def test_read_rows_rejects_invalid_header_or_cells(self):
        values = self.client.api.values.return_value
        cases = (
            ([["key", "translation"]], "expected key"),
            ([["key", "value"], ["", "No key"]], "value without key"),
            ([["key", "value"], ["bad", 42]], "cells must be text"),
        )
        for rows, message in cases:
            with self.subTest(rows=rows):
                values.get.return_value.execute.return_value = {"values": rows}

                with self.assertRaisesRegex(ValueError, message):
                    self.client.read_rows("ios_en")

    def test_replace_many_sends_one_batch_with_literal_cells_and_trailing_clear(self):
        self.client.replace_many({"ios_en": [Row("hello", "=literal")], "ios_tr": []})

        batch = self.client.api.batchUpdate
        batch.assert_called_once()
        batch.return_value.execute.assert_called_once_with()
        self.client.api.values.assert_not_called()
        self.assertEqual(batch.call_args.kwargs["spreadsheetId"], "sheet-id")
        grow, write_en, add, write_tr = batch.call_args.kwargs["body"]["requests"]
        self.assertEqual(grow, {"appendDimension": {"sheetId": 4, "dimension": "ROWS", "length": 1}})
        self.assertEqual(add["addSheet"]["properties"]["title"], "ios_tr")
        self.assertEqual(add["addSheet"]["properties"]["sheetId"], 8)
        self.assertEqual(write_tr["updateCells"]["range"]["sheetId"], 8)

        update = write_en["updateCells"]
        self.assertEqual(update["range"], {
            "sheetId": 4,
            "startRowIndex": 0,
            "startColumnIndex": 0,
            "endColumnIndex": 2,
        })
        self.assertEqual(update["fields"], "userEnteredValue")
        self.assertEqual(update["rows"][1]["values"][1]["userEnteredValue"], {"stringValue": "=literal"})
