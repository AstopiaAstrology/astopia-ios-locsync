from pathlib import Path
import unittest

from iosloc.printf import convert_android_placeholders, signature, validate_translation
from iosloc.strings_io import load


class PrintfTests(unittest.TestCase):
    def test_signature_recognizes_supported_conversions(self):
        self.assertEqual(
            signature("%@ %d %i %u %ld %lu %lld %f %.12f %x %c"),
            {
                1: "@", 2: "d", 3: "i", 4: "u", 5: "ld", 6: "lu",
                7: "lld", 8: "f", 9: "f", 10: "x", 11: "c",
            },
        )

    def test_validate_allows_positional_reordering_and_float_precision(self):
        validate_translation("%@ %@", "%1$@ %2$@")
        validate_translation("%@ %lld %f", "%3$.2f / %1$@ / %2$lld")

    def test_signature_ignores_escaped_percent_and_literal_percent_in_prose(self):
        self.assertEqual(signature("50% discount / %50 indirim / 100% / %%@ / %%2$s"), {})
        self.assertEqual(signature("%%%@"), {1: "@"})

    def test_signature_rejects_mixed_numbering(self):
        for text in ("%1$@ %d", "%@ %2$d"):
            with self.subTest(text=text):
                with self.assertRaisesRegex(ValueError, "mixes positional and sequential"):
                    signature(text)

    def test_signature_allows_consistent_reuse_but_rejects_conflicting_types(self):
        self.assertEqual(signature("%1$.2f %1$f"), {1: "f"})
        with self.assertRaisesRegex(ValueError, "argument 1 has conflicting types"):
            signature("%1$ld %1$d")

    def test_signature_rejects_malformed_positional_specifiers(self):
        for text in ("%0$@", "%2$", "%1$q"):
            with self.subTest(text=text):
                with self.assertRaisesRegex(ValueError, "invalid positional"):
                    signature(text)

    def test_validate_rejects_argument_count_position_or_type_mismatch(self):
        cases = (
            ("%@ %@", "%@"),
            ("Plain text", "%@"),
            ("%@ %d", "%d %@"),
            ("%1$@ %2$d", "%1$@ %3$d"),
            ("%1$ld", "%1$lld"),
        )
        for source, translation in cases:
            with self.subTest(source=source, translation=translation):
                with self.assertRaisesRegex(ValueError, "printf argument mismatch"):
                    validate_translation(source, translation)

    def test_validate_rejects_android_and_icu_placeholders(self):
        for text, expected_error in (
            ("%s", "Android"),
            ("%2$s", "Android"),
            ("{name}", "ICU"),
            ("{user_name, number}", "ICU"),
        ):
            with self.subTest(text=text):
                with self.assertRaisesRegex(ValueError, expected_error):
                    validate_translation("%@", text)

    def test_pull_conversion_preserves_positions_and_escaped_percent(self):
        text = "%s | %2$s | %%s | %%3$s | %5$@ | %.1f | 50% off"
        expected = "%@ | %2$@ | %%s | %%3$s | %5$@ | %.1f | 50% off"

        self.assertEqual(convert_android_placeholders(text), expected)
        self.assertEqual(convert_android_placeholders(expected), expected)
        validate_translation("%@ %d", convert_android_placeholders("%2$d %1$s"))

    def test_all_phase_zero_translations_match_english_signatures(self):
        fixtures = Path(__file__).parent / "fixtures"
        source = load(fixtures / "en.lproj" / "Localizable.strings").messages
        for locale in ("tr", "es", "fr", "pt-BR"):
            translations = load(fixtures / f"{locale}.lproj" / "Localizable.strings").messages
            with self.subTest(locale=locale):
                self.assertEqual(translations.keys(), source.keys())
                for key, value in source.items():
                    with self.subTest(key=key):
                        validate_translation(value, translations[key])
