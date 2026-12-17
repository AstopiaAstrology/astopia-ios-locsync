"""Read key/value tables and replace their A:B ranges in one atomic batch."""

import json
import os
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Row:
    key: str
    value: str = ""


class SheetClient:
    def __init__(self, spreadsheet_id: str, read_only: bool = False):
        from google.oauth2 import service_account
        from googleapiclient.discovery import build

        raw = os.environ.get("GOOGLE_SA_JSON")
        if not raw:
            raise ValueError("GOOGLE_SA_JSON is required")
        info = json.loads(raw if raw.lstrip().startswith("{") else Path(raw).read_text(encoding="utf-8"))
        scope = "https://www.googleapis.com/auth/spreadsheets"
        credentials = service_account.Credentials.from_service_account_info(
            info,
            scopes=[f"{scope}.readonly" if read_only else scope],
        )
        self.sid = spreadsheet_id
        self.api = build("sheets", "v4", credentials=credentials, cache_discovery=False).spreadsheets()

    def tabs(self):
        meta = self.api.get(spreadsheetId=self.sid, fields="sheets.properties").execute()
        return {sheet["properties"]["title"]: sheet["properties"] for sheet in meta.get("sheets", [])}

    def read_rows(self, tab: str) -> list[Row]:
        if tab not in self.tabs():
            return []
        escaped = tab.replace("'", "''")
        response = self.api.values().get(
            spreadsheetId=self.sid,
            range=f"'{escaped}'!A:B",
            valueRenderOption="UNFORMATTED_VALUE",
        ).execute()
        values = response.get("values", [])
        if not values or values[0] != ["key", "value"]:
            raise ValueError(f"{tab}: expected key|value header")
        rows = []
        for raw in values[1:]:
            key = raw[0] if raw else ""
            value = raw[1] if len(raw) > 1 else ""
            if not key and value:
                raise ValueError(f"{tab}: value without key")
            if not isinstance(key, str) or not isinstance(value, str):
                raise ValueError(f"{tab}: cells must be text")
            if key:
                rows.append(Row(key, value))
        return rows

    def replace_many(self, tables: dict[str, list[Row]]) -> None:
        tabs = self.tabs()
        requests = []
        next_id = max((properties["sheetId"] for properties in tabs.values()), default=0) + 1
        for tab, rows in tables.items():
            properties = tabs.get(tab)
            row_count = len(rows) + 1
            if properties is None:
                properties = {"sheetId": next_id}
                next_id += 1
                requests.append({"addSheet": {"properties": {
                    "sheetId": properties["sheetId"],
                    "title": tab,
                    "gridProperties": {"rowCount": max(1000, row_count), "columnCount": 2},
                }}})
            elif properties["gridProperties"]["rowCount"] < row_count:
                requests.append({"appendDimension": {
                    "sheetId": properties["sheetId"],
                    "dimension": "ROWS",
                    "length": row_count - properties["gridProperties"]["rowCount"],
                }})
            values = [["key", "value"]] + [[row.key, row.value] for row in rows]
            requests.append({"updateCells": {
                "range": {
                    "sheetId": properties["sheetId"],
                    "startRowIndex": 0,
                    "startColumnIndex": 0,
                    "endColumnIndex": 2,
                },
                "rows": [
                    {"values": [{"userEnteredValue": {"stringValue": value}} for value in row]}
                    for row in values
                ],
                "fields": "userEnteredValue",
            }})
        self.api.batchUpdate(spreadsheetId=self.sid, body={"requests": requests}).execute()
