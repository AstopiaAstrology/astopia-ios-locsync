# iosloc

Synchronizes iOS `Localizable.strings` files with Google Sheets. English owns
the key set, source text, and fallback text. The Sheet owns translations.

## Install

Python 3.10 or later is required. Run these commands in the tool repository.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
python -m unittest discover -s tests -v
```

## Configure the iOS repository

Create `iosloc.config.json` in the app repository and set the spreadsheet ID
for the environment you intend to use.

```json
{
  "spreadsheet_id": "YOUR_SPREADSHEET_ID",
  "source_locale": "en",
  "strings_dir": "AstopiaApp/Localizable",
  "locales": ["en", "tr", "es", "fr", "pt-BR"],
  "tab_prefix": "ios_"
}
```

`strings_dir` is resolved relative to the config file. The tool reads
`Localizable.strings` in each configured `.lproj` folder. Other localization
resources, including `InfoPlist.strings`, stay outside this workflow.

The tabs are `ios_en`, `ios_tr`, `ios_es`, `ios_fr`, and `ios_pt-BR`.
The header must be `key | value` in columns A and B. The tool leaves
other tabs and columns alone.

Share the spreadsheet with the service account. For local use, set
`GOOGLE_SA_JSON` to the path of its JSON file. The variable also accepts
the JSON contents for CI. Keep the credential out of Git.
`validate` and `pull` use the Sheets read-only OAuth scope. `seed` and
`push` require write access.

## Commands

Run these from the app repository. Use `--config PATH` to select a different
config file.

```sh
iosloc validate --local-only
iosloc validate --base-source /tmp/base-en.strings
iosloc validate --strict
iosloc push
iosloc seed
iosloc seed --skip-fallback
iosloc pull
```

- **Validate** checks local files and the configured tabs. Duplicate keys,
  malformed strings, orphan keys, missing Sheet rows, stale Sheet English,
  and incompatible printf arguments are errors. Blank or missing
  translations are warnings, raised to errors by `--strict`.
  `--local-only` runs without credentials.
- **Push** publishes the English key set and source text. It adds blank
  target rows for new keys, drops removed keys, and preserves existing
  translations. Preserved values that need attention appear in
  `contract_mismatch` in the JSON report.
- **Seed** is the migration command. It creates the configured tabs if needed
  and replaces their values with the local files. Missing target files or
  keys become blank cells. `--skip-fallback` also blanks target values that
  exactly equal English. Use plain `seed` to preserve valid identical copy.
- **Pull** writes the four target `Localizable.strings` files with the English
  header and key order. Missing or blank target cells use local English.
  Every target tab must have at least one nonblank translation for a current
  source key before any files are written. Seed the translations before the
  first pull.
  Existing nonblank values retain their spaces and line breaks. The English
  file stays in place as the source of truth.

For PR validation, pass the English `.strings` file from the trusted base
commit with `--base-source`. Sheet rows added or removed in that PR and
English Sheet values changed by the PR can wait for the post-merge push.
Sheet translations with valid placeholder syntax that conflict with a changed
source format are reported as warnings. If the trusted base file has a legacy
duplicate, the last value is used for the comparison. Local target files are checked
against the current source. Remove local target keys in the same change when
removing a source key.

The printf contract checks argument positions and conversion types.
`%%` is a literal percent, and numbered arguments may be reordered.
Mixed numbered and sequential arguments, Android `%s` and `%N$s`,
and ICU named placeholders fail validation. `pull` converts Android
object placeholders to `%@` and `%N$@` before checking its outputs.

`seed` and `push` send all tab updates in one atomic Sheets
`batchUpdate`. `pull` checks every translation before writing and replaces
each target file atomically. The first pull normalizes formatting to UTF-8
with no BOM and one entry per line.

The caller example limits PR validation to changes in `Localizable.strings`
or `iosloc.config.json`. A Sheets API failure reports its HTTP status and
standard reason phrase. For a 403, check the service account's access to
the spreadsheet.
