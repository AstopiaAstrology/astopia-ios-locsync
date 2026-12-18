import codecs
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from iosloc.strings_io import load, write


FIXTURES = Path(__file__).parent / "fixtures"
LOCALES = ("en", "tr", "es", "fr", "pt-BR")


class StringsIOTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "Localizable.strings"

    def test_load_reads_comments_multiline_values_and_escapes(self):
        source = (
            '/* Header: "ignore" = "comment"; */\n'
            '// More header\n'
            '"sample" /* separator */ = // value follows\n'
            '"first\n'
            r'\"quoted\" \\ \n\t\r \U00E9\UD83D\UDE00 // /* literal */";'
            '\n/* between entries */ "blank" = ""; // trailing\n'
        )
        self.path.write_bytes(codecs.BOM_UTF8 + source.encode("utf-8"))

        document = load(self.path)

        self.assertEqual(document.header, '/* Header: "ignore" = "comment"; */\n// More header')
        self.assertEqual(document.messages, {
            "sample": 'first\n"quoted" \\ \n\t\r é😀 // /* literal */',
            "blank": "",
        })

    def test_load_preserves_raw_carriage_return_and_line_feed(self):
        self.path.write_bytes(b'"key" =\r\n"first\r\nsecond";\r\n')

        self.assertEqual(load(self.path).messages, {"key": "first\r\nsecond"})

    def test_load_rejects_repeated_decoded_key(self):
        self.path.write_text('"same" = "first";\n"\\U0073ame" = "last";', encoding="utf-8")

        with self.assertRaisesRegex(ValueError, r"Localizable\.strings:2: duplicate key 'same'"):
            load(self.path)

    def test_load_rejects_malformed_entries(self):
        examples = (
            'unquoted = "value";',
            '"key" "value";',
            '"key" = raw;',
            '"key" = "value"',
            '"key" = "unfinished',
            '"key" // = "inside a comment";',
            '"key" = "value"; /* unfinished',
            r'"key" = "\Uzzzz";',
            r'"key" = "\UD800";',
        )
        for source in examples:
            with self.subTest(source=source):
                self.path.write_text(source, encoding="utf-8")

                with self.assertRaisesRegex(ValueError, r"Localizable\.strings:1:"):
                    load(self.path)

    def test_write_keeps_header_and_key_order_with_one_line_per_entry(self):
        header = "/* Source header */\n// Source comment"
        messages = {'z"key': 'Olá "friend"\\\n\t\r', "a": "line\\n"}

        write(self.path, messages, header=header)

        expected = header + '\n' + r'"z\"key" = "Olá \"friend\"\\\n\t\r";' + '\n' + r'"a" = "line\\n";' + '\n'
        self.assertEqual(self.path.read_bytes(), expected.encode("utf-8"))
        self.assertEqual(load(self.path).messages, messages)

    def test_write_round_trips_all_phase_zero_locales(self):
        for locale in LOCALES:
            with self.subTest(locale=locale):
                source = load(FIXTURES / f"{locale}.lproj" / "Localizable.strings")

                write(self.path, source.messages, header=source.header)
                first_output = self.path.read_bytes()
                round_tripped = load(self.path)

                self.assertEqual(len(source.messages), 1839)
                self.assertEqual(round_tripped, source)
                self.assertEqual(list(round_tripped.messages), list(source.messages))
                self.assertFalse(first_output.startswith(codecs.BOM_UTF8))
                row_lines = first_output.decode("utf-8").removeprefix(source.header + "\n").split("\n")
                self.assertEqual(len(row_lines), 1840)
                self.assertEqual(row_lines[-1], "")
                write(self.path, round_tripped.messages, header=round_tripped.header)
                self.assertEqual(self.path.read_bytes(), first_output)
