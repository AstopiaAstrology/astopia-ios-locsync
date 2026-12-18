"""Synchronize English source strings and target translations."""

import json
from pathlib import Path
import re
import subprocess
import tempfile

from googleapiclient.errors import HttpError

from .printf import ArgumentMismatch, convert_android_placeholders, signature, validate_translation
from .sheet import Row, SheetClient
from .strings_io import load, write


LOCALES = ["en", "tr", "es", "fr", "pt-BR"]


def load_config(path: str | Path) -> dict:
    path = Path(path)
    config = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(config, dict):
        raise ValueError("configuration must be a JSON object")
    if config.get("source_locale") != "en" or config.get("locales") != LOCALES:
        raise ValueError("expected source en and locales en, tr, es, fr, pt-BR")
    if config.get("tab_prefix") != "ios_":
        raise ValueError("tab_prefix must be ios_")
    for field in ("spreadsheet_id", "strings_dir"):
        value = config.get(field)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{field} must be a nonempty string")
    config["strings_dir"] = str((path.resolve().parent / config["strings_dir"]).resolve())
    return config


def _strings_path(config: dict, locale: str) -> Path:
    return Path(config["strings_dir"]) / f"{locale}.lproj" / "Localizable.strings"


def _sheet_client(config: dict, read_only: bool) -> SheetClient:
    try:
        return SheetClient(config["spreadsheet_id"], read_only=read_only)
    except HttpError:
        raise
    except Exception as exc:
        raise ValueError(f"could not initialize Google Sheets client ({type(exc).__name__})") from None


def _sheet_messages(client: SheetClient, tab: str) -> dict[str, str]:
    messages = {}
    for row in client.read_rows(tab):
        if row.key in messages:
            raise ValueError(f"duplicate Sheet key {row.key!r}")
        messages[row.key] = row.value
    return messages


def _base_messages(path: Path, base_ref: str) -> dict[str, str] | None:
    if not re.fullmatch(r"[0-9a-f]{7,40}", base_ref) or not base_ref.strip("0"):
        return None
    if not path.parent.is_dir():
        return {}
    result = subprocess.run(
        ["git", "-C", str(path.parent), "cat-file", "-e", f"{base_ref}^{{commit}}"],
        capture_output=True,
    )
    if result.returncode:
        return None
    result = subprocess.run(
        ["git", "-C", str(path.parent), "show", f"{base_ref}:./{path.name}"],
        capture_output=True,
    )
    if result.returncode:
        return {}
    with tempfile.TemporaryDirectory() as directory:
        base_file = Path(directory) / path.name
        base_file.write_bytes(result.stdout)
        return load(base_file, allow_duplicate_keys=True).messages


def _source_errors(messages: dict[str, str]) -> dict[str, str]:
    errors = {}
    for key, value in messages.items():
        try:
            signature(value)
        except ValueError as exc:
            errors[key] = str(exc)
    return errors


def _push_value(
    key: str, source_value: str, sheet: dict[str, str], local: dict[str, str],
    base: dict[str, str] | None, conflicts: list[str],
) -> tuple[str, bool]:
    sheet_value = sheet.get(key, "")
    local_value = local.get(key, "")
    if not local_value.strip():
        return sheet_value, False
    if key not in sheet:
        return local_value, True
    if not sheet_value.strip():
        if local_value == source_value:
            return sheet_value, False
        return local_value, True
    if base is None or local_value == base.get(key) or local_value == sheet_value:
        return sheet_value, False
    if sheet_value == base.get(key):
        return local_value, True
    conflicts.append(key)
    return sheet_value, False


def sync(
    config: dict, operation: str, skip_fallback: bool = False, client=None, base_ref: str | None = None,
) -> dict:
    if operation not in {"push", "seed", "pull"}:
        raise ValueError(f"unknown sync operation {operation!r}")
    if skip_fallback and operation != "seed":
        raise ValueError("--skip-fallback requires seed")
    if base_ref is not None and operation != "push":
        raise ValueError("--base requires push")

    source_locale = config["source_locale"]
    source_document = load(_strings_path(config, source_locale))
    source = source_document.messages
    if errors := _source_errors(source):
        key, error = next(iter(errors.items()))
        raise ValueError(f"{source_locale} local {key}: {error}")
    if client is None:
        client = _sheet_client(config, read_only=operation == "pull")

    prefix = config["tab_prefix"]
    tables, outputs, summary = {}, {}, {}
    base_available = None
    for locale in config["locales"]:
        tab = prefix + locale
        if operation == "seed":
            path = _strings_path(config, locale)
            existing = load(path).messages if locale != source_locale and path.exists() else {}
            if orphan := existing.keys() - source.keys():
                raise ValueError(f"{locale} local: orphan keys {sorted(orphan)}")
        else:
            try:
                existing = _sheet_messages(client, tab)
            except ValueError as exc:
                raise ValueError(f"{locale} Sheet: {exc}") from exc

        local, base, from_local, conflicts = {}, None, set(), []
        if operation == "push" and locale != source_locale:
            path = _strings_path(config, locale)
            local = load(path).messages if path.exists() else {}
            if base_ref is not None:
                base = _base_messages(path, base_ref)
                base_available = base is not None if base_available is None else base_available and base is not None

        values = {}
        mismatched = []
        for key, source_value in source.items():
            if operation == "push" and locale != source_locale:
                value, changed = _push_value(key, source_value, existing, local, base, conflicts)
                if changed:
                    from_local.add(key)
            else:
                value = source_value if locale == source_locale else existing.get(key, "")
            if skip_fallback and locale != source_locale and value == source_value:
                value = ""
            if operation == "pull" and locale != source_locale:
                value = convert_android_placeholders(value)
            if value.strip() and locale != source_locale:
                try:
                    validate_translation(source_value, value)
                except ValueError as exc:
                    if key in from_local:
                        raise ValueError(f"{locale} local {key}: {exc}") from exc
                    if operation != "push":
                        dataset = "local" if operation == "seed" else "Sheet"
                        raise ValueError(f"{locale} {dataset} {key}: {exc}") from exc
                    mismatched.append(key)
            values[key] = value

        missing = sum(not value.strip() for value in values.values())
        summary[locale] = {"total": len(source), "missing": missing}
        if mismatched:
            summary[locale]["contract_mismatch"] = sorted(mismatched)
        if from_local:
            summary[locale]["from_local"] = sorted(from_local)
        if conflicts:
            summary[locale]["sheet_kept_conflicts"] = sorted(conflicts)
        if operation == "pull":
            if locale != source_locale:
                if missing == len(source):
                    raise ValueError(f"{tab} has no nonblank translations for current keys. Run seed before pull.")
                outputs[locale] = {key: value if value.strip() else source[key] for key, value in values.items()}
        else:
            tables[tab] = [Row(key, values[key]) for key in sorted(values)]

    if operation == "pull":
        for locale, messages in outputs.items():
            path = _strings_path(config, locale)
            if path.exists() and load(path, allow_duplicate_keys=True).messages == messages:
                summary[locale]["file_unchanged"] = True
                continue
            write(path, messages, header=source_document.header)
    else:
        client.replace_many(tables)
    report = {"op": operation, "summary": summary}
    if base_ref is not None:
        report["base"] = "used" if base_available else "unavailable: only new or blank Sheet cells took local values"
    return report


def validate(
    config: dict, strict: bool = False, local_only: bool = False,
    base_source: str | Path | None = None, client=None,
) -> tuple[dict, int]:
    source_locale = config["source_locale"]
    source = load(_strings_path(config, source_locale)).messages
    base = load(base_source, allow_duplicate_keys=True).messages if base_source is not None else None
    added = source.keys() - base.keys() if base is not None else set()
    deleted = base.keys() - source.keys() if base is not None else set()
    changed = {key for key in source.keys() & base.keys() if source[key] != base[key]} if base is not None else set()
    invalid_source = _source_errors(source)
    errors = [f"{source_locale} local {key}: {error}" for key, error in invalid_source.items()]
    warnings = []
    if not local_only and client is None:
        client = _sheet_client(config, read_only=True)

    for locale in config["locales"]:
        datasets = {}
        try:
            datasets["local"] = source if locale == source_locale else load(_strings_path(config, locale)).messages
        except (ValueError, OSError) as exc:
            errors.append(f"{locale} local: {exc}")
        if not local_only:
            try:
                datasets["Sheet"] = _sheet_messages(client, config["tab_prefix"] + locale)
            except (ValueError, OSError) as exc:
                errors.append(f"{locale} Sheet: {exc}")

        for label, values in datasets.items():
            in_sheet = label == "Sheet"
            orphan = values.keys() - source.keys() - (deleted if in_sheet else set())
            if orphan:
                errors.append(f"{locale} {label}: orphan keys {sorted(orphan)}")
            if in_sheet and (missing_rows := source.keys() - values.keys() - added):
                errors.append(f"{locale} Sheet: missing rows {sorted(missing_rows)}")
            missing = {key for key in source if not values.get(key, "").strip()}
            if missing:
                warnings.append(f"{locale} {label}: {len(missing)} missing/blank translations")
                if strict and missing - (added if in_sheet else set()):
                    errors.append(f"{locale} {label}: untranslated keys (strict)")

            for key, value in values.items():
                if key not in source or key in invalid_source or not value.strip():
                    continue
                try:
                    validate_translation(source[key], value)
                except ArgumentMismatch as exc:
                    if in_sheet and key in changed:
                        warnings.append(f"{locale} Sheet {key}: {exc} (source changed in this PR)")
                    else:
                        errors.append(f"{locale} {label} {key}: {exc}")
                except ValueError as exc:
                    errors.append(f"{locale} {label} {key}: {exc}")

            if in_sheet and locale == source_locale:
                stale = {key for key in source.keys() & values.keys() if source[key] != values[key]}
                if stale - changed - added:
                    errors.append(f"{source_locale} Sheet: stale source values {sorted(stale - changed - added)}")

    return {
        "op": "validate",
        "errors": errors,
        "warnings": warnings,
        "source_changes": {"added": sorted(added), "deleted": sorted(deleted), "changed": sorted(changed)},
    }, int(bool(errors))
