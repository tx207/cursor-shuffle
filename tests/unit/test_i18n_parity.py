"""Translation parity and usage checks (Qt-free)."""

from __future__ import annotations

import ast
import re
import unittest
from pathlib import Path

from cursor_shuffle.core.i18n import EN_TRANSLATIONS, VI_TRANSLATIONS, Translator, tr

ROOT = Path(__file__).resolve().parents[2]
PLACEHOLDER = re.compile(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}")
CALL = re.compile(r"\b(?:tr_key|tr)\(\s*\"([a-z0-9_]+)\"")


def _translations() -> dict[str, dict[str, str]]:
    return {"en": EN_TRANSLATIONS, "vi": VI_TRANSLATIONS}


class TranslationParityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.dicts = _translations()
        self.assertIn("en", self.dicts)
        self.assertIn("vi", self.dicts)

    def test_same_keys_in_both_languages(self) -> None:
        english = set(self.dicts["en"])
        vietnamese = set(self.dicts["vi"])
        self.assertEqual(sorted(english - vietnamese), [], "keys missing from Vietnamese")
        self.assertEqual(sorted(vietnamese - english), [], "keys missing from English")

    def test_placeholders_match(self) -> None:
        for key, english in self.dicts["en"].items():
            vietnamese = self.dicts["vi"][key]
            self.assertEqual(
                sorted(set(PLACEHOLDER.findall(english))),
                sorted(set(PLACEHOLDER.findall(vietnamese))),
                f"placeholders differ for {key!r}",
            )

    def test_no_empty_or_untranslated_values(self) -> None:
        for language, mapping in self.dicts.items():
            for key, value in mapping.items():
                self.assertTrue(value.strip(), f"{language}:{key} is empty")
                self.assertNotEqual(key, value, f"{language}:{key} is not translated")

    def test_unknown_key_falls_back_to_the_key(self) -> None:
        translator = Translator("en")
        self.assertEqual(translator.tr("this_key_does_not_exist"), "this_key_does_not_exist")
        self.assertTrue(tr("no_such_key"))

    def test_language_switch_changes_known_key(self) -> None:
        english = Translator("en").tr("status_default")
        vietnamese = Translator("vi").tr("status_default")
        self.assertTrue(english)
        self.assertTrue(vietnamese)
        self.assertNotEqual(english, vietnamese)

    def test_mixed_pack_hint_names_the_automation_mode(self) -> None:
        """The Mixed pack description must quote the real per-role trigger label."""
        for language, mapping in self.dicts.items():
            with self.subTest(language=language):
                mode = mapping["trig_per_role"]
                self.assertIn(
                    mode,
                    mapping["mixed_pack_hint"],
                    f"{language}: mixed_pack_hint no longer mentions the separate mode",
                )
                self.assertIn(
                    mode,
                    mapping["mixed_pack_subtitle"],
                    f"{language}: Mixed pack subtitle no longer names the Automation mode",
                )
                self.assertIn(
                    mapping["mixed_pack_name"],
                    mapping["trig_per_role_hint"],
                    f"{language}: Automation hint no longer points to the Mixed pack",
                )

    def test_click_counter_copy_never_refers_to_manual_presses(self) -> None:
        for key in ("clicks_needed", "conflict_too_frequent", "conflict_clicks_one", "how_works_modes"):
            with self.subTest(key=key):
                self.assertIn("global", self.dicts["en"][key].lower())
                self.assertIn("click chuột toàn cục", self.dicts["vi"][key])
        self.assertIn("tray", self.dicts["en"]["trig_clicks_hint"].lower())
        self.assertIn("khay", self.dicts["vi"]["trig_clicks_hint"])

    def test_every_key_used_in_source_exists(self) -> None:
        used: dict[str, set[str]] = {}
        for path in sorted((ROOT / "cursor_shuffle").rglob("*.py")):
            for key in CALL.findall(path.read_text(encoding="utf-8")):
                used.setdefault(key, set()).add(path.name)
        missing = {
            key: sorted(files)
            for key, files in used.items()
            if key not in self.dicts["en"]
        }
        self.assertEqual(missing, {}, "translation keys referenced but not defined")

    def test_reserved_keyword_is_never_passed(self) -> None:
        """``tr(key, **kwargs)`` reserves ``key``; passing it raises TypeError."""
        reserved = re.compile(r"\b(?:tr_key|tr)\(\s*\"[a-z0-9_]+\"[^)]*\bkey\s*=")
        offenders = [
            path.name
            for path in sorted((ROOT / "cursor_shuffle").rglob("*.py"))
            if reserved.search(path.read_text(encoding="utf-8"))
        ]
        self.assertEqual(offenders, [])

    def test_archive_and_backup_errors_are_translated(self) -> None:
        """A rewrite once swapped these ``tr()`` calls for English literals."""
        literals = [
            f"{name}.py:{node.lineno}"
            for name in ("core/archive_safe", "services/backup")
            for node in ast.walk(
                ast.parse((ROOT / "cursor_shuffle" / f"{name}.py").read_text(encoding="utf-8"))
            )
            if isinstance(node, ast.Raise)
            and isinstance(node.exc, ast.Call)
            and node.exc.args
            and isinstance(node.exc.args[0], (ast.Constant, ast.JoinedStr))
        ]
        self.assertEqual(literals, [])

    def test_format_arguments_match_placeholders(self) -> None:
        """Catch ``tr_key("x", name=…)`` where the string has no ``{name}``."""
        pattern = re.compile(r"\b(?:tr_key|tr)\(\s*\"([a-z0-9_]+)\"((?:\s*,\s*[^)]*)?)\)")
        problems: list[str] = []
        for path in sorted((ROOT / "cursor_shuffle").rglob("*.py")):
            for match in pattern.finditer(path.read_text(encoding="utf-8")):
                key, tail = match.group(1), match.group(2)
                if key not in self.dicts["en"]:
                    continue
                supplied = set(re.findall(r"([a-zA-Z_][a-zA-Z0-9_]*)\s*=", tail))
                supplied.discard("self")
                expected = set(PLACEHOLDER.findall(self.dicts["en"][key]))
                unexpected = supplied - expected
                if unexpected and supplied:
                    problems.append(f"{path.name}: {key} got {sorted(unexpected)}")
        self.assertEqual(problems, [])


if __name__ == "__main__":
    unittest.main()
