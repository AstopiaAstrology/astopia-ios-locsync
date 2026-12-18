from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from googleapiclient.errors import HttpError

from iosloc.__main__ import main
from iosloc.core import load_config, sync, validate
from iosloc.sheet import Row
from iosloc.strings_io import load, write


LOCALES = ("en", "tr", "es", "fr", "pt-BR")


class FakeSheet:
    def __init__(self):
        self.tables = {"Sheet1": [Row("unrelated", "Keep me")]}
        self.reads = []
        self.writes = 0

    def read_rows(self, tab):
        self.reads.append(tab)
        return self.tables.get(tab, [])

    def replace_many(self, tables):
        self.tables.update(tables)
        self.writes += 1


class CoreTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.config_path = self.root / "iosloc.config.json"
        self.config_data = {
            "spreadsheet_id": "fake-sheet",
            "source_locale": "en",
            "locales": list(LOCALES),
            "strings_dir": "Localizable",
            "tab_prefix": "ios_",
        }
        self.config_path.write_text(json.dumps(self.config_data), encoding="utf-8")
        self.config = load_config(self.config_path)
        self.source = {"z_greeting": "Hello %@", "a_brand": "Astopia", "retired": "Old message"}
        for locale in LOCALES:
            write(self.path(locale), self.source, header=f"/* {locale} header */")
        self.sheet = FakeSheet()

    def path(self, locale):
        return self.root / "Localizable" / f"{locale}.lproj" / "Localizable.strings"

    def test_config_resolves_paths_and_rejects_wrong_source_locales_or_prefix(self):
        self.assertEqual(Path(self.config["strings_dir"]), self.root.resolve() / "Localizable")
        for changed in (
            {"source_locale": "tr"}, {"locales": ["en", "tr"]},
            {"tab_prefix": "web_"}, {"spreadsheet_id": ""},
        ):
            with self.subTest(changed=changed):
                self.config_path.write_text(json.dumps(self.config_data | changed), encoding="utf-8")
                with self.assertRaises(ValueError):
                    load_config(self.config_path)

    def test_seed_writes_all_tabs_at_once_and_skip_fallback_is_opt_in(self):
        write(self.path("tr"), {"z_greeting": " Merhaba %@\n", "a_brand": "Astopia"})
        self.path("es").unlink()
        sync(self.config, "seed", client=self.sheet)

        self.assertEqual(self.sheet.writes, 1)
        self.assertEqual(self.sheet.reads, [])
        self.assertEqual(set(self.sheet.tables), {"Sheet1", *(f"ios_{locale}" for locale in LOCALES)})
        self.assertEqual(self.sheet.tables["Sheet1"], [Row("unrelated", "Keep me")])
        self.assertEqual(
            self.sheet.tables["ios_tr"], [Row("a_brand", "Astopia"), Row("retired"), Row("z_greeting", " Merhaba %@\n")]
        )
        self.assertEqual(self.sheet.tables["ios_es"], [Row(key) for key in sorted(self.source)])

        sync(self.config, "seed", skip_fallback=True, client=self.sheet)

        self.assertEqual(self.sheet.tables["ios_tr"][0], Row("a_brand"))
        self.assertEqual(self.sheet.tables["ios_tr"][2], Row("z_greeting", " Merhaba %@\n"))
        self.assertEqual(self.sheet.tables["ios_en"][0], Row("a_brand", "Astopia"))

    def test_seed_rejects_invalid_or_orphan_translations_before_write(self):
        for invalid in ({"unknown": "Text"}, {"z_greeting": "Bonjour %s"}):
            with self.subTest(invalid=invalid):
                write(self.path("pt-BR"), invalid)
                with self.assertRaisesRegex(ValueError, "pt-BR"):
                    sync(self.config, "seed", client=self.sheet)
                self.assertEqual(self.sheet.writes, 0)

    def test_push_updates_source_keeps_translations_and_reports_contract_changes(self):
        sync(self.config, "seed", client=self.sheet)
        self.sheet.tables["ios_tr"] = [Row("z_greeting", "Merhaba %@"), Row("a_brand", "Astopia")]
        updated = {"z_greeting": "You have %d notifications", "new": "New", "a_brand": "Astopia"}
        write(self.path("en"), updated)

        report = sync(self.config, "push", client=self.sheet)

        self.assertEqual(self.sheet.writes, 2)
        self.assertEqual(self.sheet.tables["ios_en"], [Row(key, updated[key]) for key in sorted(updated)])
        self.assertEqual(
            self.sheet.tables["ios_tr"], [Row("a_brand", "Astopia"), Row("new"), Row("z_greeting", "Merhaba %@")]
        )
        self.assertEqual(report["summary"]["tr"]["contract_mismatch"], ["z_greeting"])
        self.assertEqual(self.sheet.tables["Sheet1"], [Row("unrelated", "Keep me")])

    def git(self, *args):
        return subprocess.run(
            ["git", "-C", str(self.root), *args], check=True, capture_output=True, text=True,
        ).stdout.strip()

    def commit_all(self):
        self.git("add", "-A")
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "-q", "-m", "Update")
        return self.git("rev-parse", "HEAD")

    def tr_sheet(self):
        return {row.key: row.value for row in self.sheet.tables["ios_tr"]}

    def test_push_sends_new_key_translations_including_values_equal_to_english(self):
        write(self.path("tr"), {"z_greeting": "Merhaba %@", "a_brand": "Astopia", "retired": "Eski mesaj"})
        sync(self.config, "seed", client=self.sheet)
        source = self.source | {"paywall": "Go Premium", "brand_copy": "Astopia Plus"}
        write(self.path("en"), source)
        write(self.path("tr"), self.load_tr() | {"paywall": "Premium'a Geç", "brand_copy": "Astopia Plus"})

        report = sync(self.config, "push", client=self.sheet)

        self.assertEqual(self.tr_sheet()["paywall"], "Premium'a Geç")
        self.assertEqual(self.tr_sheet()["brand_copy"], "Astopia Plus")
        self.assertEqual(report["summary"]["tr"]["from_local"], ["brand_copy", "paywall"])

    def test_push_does_not_fill_a_blank_sheet_cell_with_an_english_fallback_copy(self):
        write(self.path("tr"), {"z_greeting": "Merhaba %@", "a_brand": "Astopya", "retired": "Eski mesaj"})
        sync(self.config, "seed", client=self.sheet)
        self.sheet.tables["ios_tr"] = [Row("a_brand", ""), Row("retired", ""), Row("z_greeting", "Merhaba %@")]
        write(self.path("tr"), {"z_greeting": "Merhaba %@", "a_brand": "Astopia", "retired": "Yeni mesaj"})

        report = sync(self.config, "push", client=self.sheet)

        self.assertEqual(self.tr_sheet()["a_brand"], "")
        self.assertEqual(self.tr_sheet()["retired"], "Yeni mesaj")
        self.assertEqual(report["summary"]["tr"]["from_local"], ["retired"])

    def load_tr(self):
        return load(self.path("tr")).messages

    def test_push_with_base_sends_changed_value_and_keeps_unrelated_sheet_edits(self):
        self.git("init", "-q")
        write(self.path("tr"), {"z_greeting": "Merhaba %@", "a_brand": "Astopya", "retired": "Eski mesaj"})
        sync(self.config, "seed", client=self.sheet)
        base = self.commit_all()
        self.sheet.tables["ios_tr"] = [
            Row("a_brand", "Astopya"), Row("retired", "Business edit"), Row("z_greeting", "Merhaba %@"),
        ]
        write(self.path("tr"), self.load_tr() | {"z_greeting": "Selam %@"})
        self.commit_all()

        report = sync(self.config, "push", client=self.sheet, base_ref=base)

        self.assertEqual(self.tr_sheet()["z_greeting"], "Selam %@")
        self.assertEqual(self.tr_sheet()["retired"], "Business edit")
        self.assertEqual(report["base"], "used")

    def test_push_keeps_sheet_when_both_sides_changed_and_reports_conflict(self):
        self.git("init", "-q")
        write(self.path("tr"), {"z_greeting": "Merhaba %@", "a_brand": "Astopya", "retired": "Eski mesaj"})
        sync(self.config, "seed", client=self.sheet)
        base = self.commit_all()
        self.sheet.tables["ios_tr"] = [
            Row("a_brand", "Astopya"), Row("retired", "Eski mesaj"), Row("z_greeting", "Business %@"),
        ]
        write(self.path("tr"), self.load_tr() | {"z_greeting": "Developer %@"})
        self.commit_all()

        report = sync(self.config, "push", client=self.sheet, base_ref=base)

        self.assertEqual(self.tr_sheet()["z_greeting"], "Business %@")
        self.assertEqual(report["summary"]["tr"]["sheet_kept_conflicts"], ["z_greeting"])

    def test_push_without_usable_base_only_fills_new_or_blank_cells(self):
        self.git("init", "-q")
        write(self.path("tr"), {"z_greeting": "Merhaba %@", "a_brand": "Astopya", "retired": "Eski mesaj"})
        sync(self.config, "seed", client=self.sheet)
        self.commit_all()
        self.sheet.tables["ios_tr"] = [Row("a_brand", "Astopya"), Row("retired", ""), Row("z_greeting", "Merhaba %@")]
        write(self.path("tr"), self.load_tr() | {"z_greeting": "Selam %@"})

        for base in (None, "0" * 40, "f" * 40):
            with self.subTest(base=base):
                report = sync(self.config, "push", client=self.sheet, base_ref=base)
                self.assertEqual(self.tr_sheet()["z_greeting"], "Merhaba %@")
                self.assertEqual(self.tr_sheet()["retired"], "Eski mesaj")
                if base is not None:
                    self.assertTrue(report["base"].startswith("unavailable"))

    def test_push_rejects_invalid_local_translation_before_writing(self):
        sync(self.config, "seed", client=self.sheet)
        write(self.path("en"), self.source | {"count": "%d items"})
        write(self.path("fr"), self.source | {"count": "%s articles"})
        writes = self.sheet.writes

        with self.assertRaisesRegex(ValueError, "fr local count"):
            sync(self.config, "push", client=self.sheet)
        self.assertEqual(self.sheet.writes, writes)

    def test_pull_leaves_files_with_same_values_untouched_and_rewrites_changed_ones(self):
        write(self.path("tr"), {"z_greeting": "Merhaba %@", "a_brand": "Astopya", "retired": "Eski mesaj"})
        write(self.path("es"), {"z_greeting": "Hola %@", "a_brand": "Astopia", "retired": "Viejo"})
        sync(self.config, "seed", client=self.sheet)
        self.path("tr").write_text(
            '"retired" =  "Eski mesaj";\n"a_brand" = "Astopya";\n"z_greeting" = "Merhaba %@";\n', encoding="utf-8",
        )
        tr_before = self.path("tr").read_bytes()
        self.sheet.tables["ios_es"] = [Row("a_brand", "Astopia"), Row("retired", "Antiguo"), Row("z_greeting", "Hola %@")]

        report = sync(self.config, "pull", client=self.sheet)

        self.assertEqual(self.path("tr").read_bytes(), tr_before)
        self.assertTrue(report["summary"]["tr"]["file_unchanged"])
        self.assertEqual(load(self.path("es")).messages["retired"], "Antiguo")
        self.assertNotIn("file_unchanged", report["summary"]["es"])

    def test_base_is_only_accepted_for_push(self):
        with self.assertRaisesRegex(ValueError, "--base requires push"):
            sync(self.config, "pull", client=self.sheet, base_ref="abc1234")

    def test_pull_uses_english_order_header_and_fallback_and_converts_android(self):
        write(self.path("en"), self.source, header="/* Source header */")
        before = self.path("en").read_bytes()
        info_plist = self.path("tr").with_name("InfoPlist.strings")
        info_plist.write_text('"permission" = "Keep me";', encoding="utf-8")
        sync(self.config, "seed", client=self.sheet)
        self.sheet.tables["ios_en"][0] = Row("a_brand", "Stale Sheet English")
        self.sheet.tables["ios_tr"] = [
            Row("a_brand", " \t"), Row("z_greeting", " Merhaba %1$s\n"), Row("orphan", "Old"),
        ]

        report = sync(self.config, "pull", client=self.sheet)

        self.assertEqual(report["summary"]["tr"]["missing"], 2)
        self.assertEqual(self.sheet.writes, 1)
        self.assertEqual(self.path("en").read_bytes(), before)
        self.assertEqual(info_plist.read_text(encoding="utf-8"), '"permission" = "Keep me";')
        tr = load(self.path("tr"))
        self.assertEqual(tr.header, "/* Source header */")
        self.assertEqual(list(tr.messages), list(self.source))
        self.assertEqual(tr.messages, self.source | {"z_greeting": " Merhaba %1$@\n"})

    def test_bad_sheet_data_leaves_files_and_sheet_untouched(self):
        sync(self.config, "seed", client=self.sheet)
        self.sheet.tables["ios_pt-BR"].append(Row("a_brand", "Duplicate"))
        before = {locale: self.path(locale).read_bytes() for locale in LOCALES}
        with self.assertRaisesRegex(ValueError, "pt-BR.*duplicate Sheet key"):
            sync(self.config, "push", client=self.sheet)
        self.sheet.tables["ios_pt-BR"] = [Row("z_greeting", "Olá {name}")]
        with self.assertRaisesRegex(ValueError, "pt-BR.*z_greeting.*ICU"):
            sync(self.config, "pull", client=self.sheet)
        self.assertEqual(self.sheet.writes, 1)
        self.assertEqual({locale: self.path(locale).read_bytes() for locale in LOCALES}, before)

    def test_pull_refuses_unseeded_target_before_writing_any_files(self):
        sync(self.config, "seed", client=self.sheet)
        self.sheet.tables["ios_tr"] = [Row("z_greeting", "Merhaba %@")]
        self.path("pt-BR").write_text('"keep" = "Keep me";\n', encoding="utf-8")
        before = {locale: self.path(locale).read_bytes() for locale in LOCALES}

        for rows in (None, [], [Row("z_greeting", " \t")], [Row("orphan", "Old translation")]):
            with self.subTest(rows=rows):
                self.sheet.tables.pop("ios_pt-BR", None)
                if rows is not None:
                    self.sheet.tables["ios_pt-BR"] = rows
                with self.assertRaisesRegex(ValueError, "ios_pt-BR.*no nonblank translations"):
                    sync(self.config, "pull", client=self.sheet)
                self.assertEqual({locale: self.path(locale).read_bytes() for locale in LOCALES}, before)
        self.assertEqual(self.sheet.writes, 1)

    def test_validate_checks_local_files_and_strict_missing_without_a_client(self):
        write(self.path("tr"), {"z_greeting": "Merhaba %@", "a_brand": " \t"})
        with patch("iosloc.core.SheetClient") as factory:
            report, code = validate(self.config, local_only=True)
            strict_report, strict_code = validate(self.config, local_only=True, strict=True)
        factory.assert_not_called()

        self.assertEqual(code, 0, report)
        self.assertIn("tr local: 2 missing/blank translations", report["warnings"])
        self.assertEqual(strict_code, 1)
        self.assertIn("tr local: untranslated keys (strict)", strict_report["errors"])

        self.path("es").write_text('"key" = "first";\n"key" = "second";', encoding="utf-8")
        write(self.path("fr"), self.source | {"orphan": "Old"})
        report, code = validate(self.config, local_only=True)
        self.assertEqual(code, 1)
        self.assertTrue(any("es local" in item and "duplicate" in item for item in report["errors"]))
        self.assertIn("fr local: orphan keys ['orphan']", report["errors"])

    def test_validate_checks_sheet_for_missing_or_orphan_rows_and_stale_english(self):
        sync(self.config, "seed", client=self.sheet)
        self.sheet.tables["ios_en"][0] = Row("a_brand", "Old brand")
        self.sheet.tables["ios_tr"].pop(0)
        self.sheet.tables["ios_es"].append(Row("orphan", "Old"))
        self.sheet.tables["ios_fr"][-1] = Row("z_greeting", "Bonjour %s")
        report, code = validate(self.config, client=self.sheet)

        self.assertEqual(code, 1)
        self.assertIn("en Sheet: stale source values ['a_brand']", report["errors"])
        self.assertIn("tr Sheet: missing rows ['a_brand']", report["errors"])
        self.assertIn("es Sheet: orphan keys ['orphan']", report["errors"])
        self.assertTrue(any("fr Sheet z_greeting" in item and "Android" in item for item in report["errors"]))
        self.assertEqual(self.sheet.writes, 1)

    def test_base_source_tolerates_only_sheet_rows_affected_by_the_pr(self):
        sync(self.config, "seed", client=self.sheet)
        base = self.root / "base.strings"
        write(base, self.source)
        changed = {"z_greeting": "Count: %d", "a_brand": "Astopia", "added": "New"}
        for locale in LOCALES:
            write(self.path(locale), changed)

        report, code = validate(self.config, base_source=base, client=self.sheet)

        self.assertEqual(code, 0, report)
        self.assertEqual(
            report["source_changes"], {"added": ["added"], "deleted": ["retired"], "changed": ["z_greeting"]}
        )
        self.assertTrue(any("pt-BR Sheet z_greeting" in item for item in report["warnings"]))
        self.assertEqual(validate(self.config, client=self.sheet)[1], 1)

        self.sheet.tables["ios_tr"][-1] = Row("z_greeting", "Merhaba %s")
        self.sheet.tables["ios_es"].pop(0)
        report, code = validate(self.config, base_source=base, client=self.sheet)
        self.assertEqual(code, 1)
        self.assertIn("es Sheet: missing rows ['a_brand']", report["errors"])
        self.assertTrue(any("tr Sheet z_greeting" in item and "Android" in item for item in report["errors"]))

    def test_base_source_uses_last_duplicate_without_relaxing_current_file_checks(self):
        base = self.root / "base.strings"
        base.write_bytes(b'"z_greeting" = "First %@";\n' + self.path("en").read_bytes())

        report, code = validate(self.config, local_only=True, base_source=base)

        self.assertEqual(code, 0, report)
        self.assertEqual(report["source_changes"], {"added": [], "deleted": [], "changed": []})
        self.path("en").write_bytes(base.read_bytes())
        with self.assertRaisesRegex(ValueError, "duplicate key 'z_greeting'"):
            validate(self.config, local_only=True, base_source=base)

    def test_network_operations_choose_the_correct_scope(self):
        with patch("iosloc.core.SheetClient", return_value=self.sheet) as factory:
            sync(self.config, "seed")
            factory.assert_called_once_with("fake-sheet", read_only=False)
            factory.reset_mock()
            sync(self.config, "push")
            factory.assert_called_once_with("fake-sheet", read_only=False)
            factory.reset_mock()
            sync(self.config, "pull")
            factory.assert_called_once_with("fake-sheet", read_only=True)
            factory.reset_mock()
            validate(self.config)
            factory.assert_called_once_with("fake-sheet", read_only=True)

    def test_cli_runs_local_validation_and_sanitizes_client_initialization_errors(self):
        config_args = ["--config", str(self.config_path)]
        with redirect_stdout(StringIO()) as output:
            code = main(["validate", "--local-only", *config_args])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output.getvalue())["op"], "validate")

        with patch("iosloc.core.SheetClient", side_effect=ValueError("private credential contents")):
            with redirect_stdout(StringIO()) as output:
                code = main(["push", *config_args])
        self.assertEqual(code, 1)
        self.assertNotIn("private credential contents", output.getvalue())
        self.assertIn("Google Sheets", json.loads(output.getvalue())["error"])

    def test_cli_reports_sheet_http_status_without_response_body_or_url(self):
        error = HttpError(
            SimpleNamespace(status=403, reason="Forbidden"),
            b'{"error":{"message":"Private response data"}}',
            uri="https://example.invalid/private-request-data",
        )
        with patch("iosloc.core.SheetClient", side_effect=error):
            with redirect_stdout(StringIO()) as output:
                code = main(["pull", "--config", str(self.config_path)])

        self.assertEqual(code, 1)
        self.assertIn("403 Forbidden", json.loads(output.getvalue())["error"])
        self.assertNotIn("Private response data", output.getvalue())
        self.assertNotIn("private-request-data", output.getvalue())
