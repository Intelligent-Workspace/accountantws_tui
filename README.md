# accountantws_tui

A terminal app that adds functionality on top of AccountantWS and reads its data through the AccountantWS HTTP API.

Layers (each depends only on the one below):

- `ui/` Textual screens and `cli/` command-line commands. Neither contains business logic.
- `domain/` What the app does (for example exporting a client's files). Depends on the `api` layer through small interfaces, so it is testable without a server.
- `api/` The only code that talks HTTP: login, cookies, CSRF, and one class per API area.

Run the TUI: `accountantws-tui` (no arguments). Run the CLI: `accountantws-tui <command> ...`. Test: `pytest`. (With the virtual environment active, see below; otherwise
`.venv/bin/accountantws-tui` on macOS and Linux, `.venv\Scripts\accountantws-tui.exe` on Windows.)

Every feature exists in both front ends (`ui/pages/` and `cli/commands/`); `tests/test_parity.py` enforces it.

## Setup on a new machine

Works on macOS, Linux and Windows. You need three things: **Python 3.11 or newer**, **git**, and (only for redacting scans and pictures) **Tesseract**.
Everything else is installed by `pip` from the **lock files**: `requirements.lock` (what the app needs) and `requirements-dev.lock` (plus the test tools).
They pin every package to the exact version and checksum that was tested, and one file works on macOS, Linux and Windows (Python 3.11 and newer), so every
machine gets the same versions. `pyproject.toml` only says what is needed (`pip install -e ".[dev]"` ignores the lock files and takes the newest versions).

**Update the locked versions** (for example to take a security fix), on any machine with [uv](https://docs.astral.sh/uv/), then run the tests and commit both files:

```
uv pip compile pyproject.toml --universal --python-version 3.11 --generate-hashes -o requirements.lock
uv pip compile pyproject.toml --extra dev --universal --python-version 3.11 --generate-hashes -o requirements-dev.lock
```

Change a dependency in `pyproject.toml` first, then compile again.

### macOS

```bash
brew install python@3.11 git tesseract
git clone <this repository's URL> accountantws_tui && cd accountantws_tui
python3.11 -m venv .venv
source .venv/bin/activate
pip install --require-hashes -r requirements-dev.lock   # the exact versions that were tested (requirements.lock: without the test tools)
pip install -e . --no-deps
```

### Linux (Debian / Ubuntu; use your own package manager elsewhere)

```bash
sudo apt install python3 python3-venv git tesseract-ocr
git clone <this repository's URL> accountantws_tui && cd accountantws_tui
python3 -m venv .venv                # python must be 3.11 or newer: check with `python3 --version`
source .venv/bin/activate
pip install --require-hashes -r requirements-dev.lock
pip install -e . --no-deps
```

### Windows (PowerShell)

```powershell
winget install Python.Python.3.11 Git.Git UB-Mannheim.TesseractOCR      # or install each from its website
# open a NEW PowerShell window so the new programs are found, then:
git clone <this repository's URL> accountantws_tui
cd accountantws_tui
py -3.11 -m venv .venv
.venv\Scripts\Activate.ps1          # if it says scripts are disabled: Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
pip install --require-hashes -r requirements-dev.lock
pip install -e . --no-deps
```

Use Windows Terminal (or PowerShell 7) for the TUI; the old `cmd.exe` window draws it badly. Notes for Windows:

- **Tesseract**: its installer does not add itself to the PATH, but this app also looks in its usual install folders. If it still says Tesseract was not found, set
  `TESSERACT_CMD` to the full path of `tesseract.exe` (it works on every system):
  `$env:TESSERACT_CMD = "C:\Program Files\Tesseract-OCR\tesseract.exe"` (permanently: `setx TESSERACT_CMD "..."`). Without Tesseract, files that need OCR cannot be redacted: they are kept in
  `unredacted\` with that reason (never in `redacted\`).
- **Private folders**: Windows has no owner-only permission bits, so the `unredacted\` folders and the key file are restricted to your account with `icacls`.
  If that is not possible (for example a drive that does not support access lists) the result says so ("Note: Could not restrict...").
- **Long paths**: Windows refuses paths of 260 characters. The app shortens file names to stay under 240 (keeping the extension). With very deep folders, or a long
  destination folder, save to a short path such as `C:\out`, or switch on long paths in Windows.
- **File names**: names Windows cannot store (`CON`, `NUL`, trailing dots or spaces...) are changed (`_CON.pdf`) on every system, so a folder looks the same everywhere.

### Check it works, then use it

```
pytest                                   # about a minute; needs the dev lock file (requirements-dev.lock) installed
accountantws-tui exit-codes              # no login needed: prints the exit-code table if the install works
```

Set the connection details once per terminal (or pass them as flags; see `accountantws-tui usage`):

```bash
# macOS / Linux
export ACCOUNTANTWS_URL=https://api.example.com ACCOUNTANTWS_ADMIN_CODE=3_Example_Firm ACCOUNTANTWS_EMAIL=me@firm.com
export ACCOUNTANTWS_PASSWORD=...
```

```powershell
# Windows PowerShell
$env:ACCOUNTANTWS_URL = "https://api.example.com"; $env:ACCOUNTANTWS_ADMIN_CODE = "3_Example_Firm"; $env:ACCOUNTANTWS_EMAIL = "me@firm.com"
$env:ACCOUNTANTWS_PASSWORD = "..."
```

Where things are kept, per user (never inside this folder, so they cannot be committed): the settings (no password) in `~/.config/accountantws_tui/settings.json` and the
redaction key in `~/.config/accountantws_tui/redaction.key` (on Windows: `C:\Users\<you>\.config\accountantws_tui\`). Use the **same redaction key** on every machine
(copy the key file, or set `ACCOUNTANTWS_REDACTION_KEY`) if tokens such as `[SSN-KTBHRQZD]` must match between machines.

## CLI (for scripts and agents)

```
export ACCOUNTANTWS_URL=https://api.example.com ACCOUNTANTWS_ADMIN_CODE=3_Firm ACCOUNTANTWS_EMAIL=me@firm.com
export ACCOUNTANTWS_PASSWORD=...        # or: echo "$PW" | accountantws-tui --password-stdin ...   (PowerShell: see "Setup on a new machine")

accountantws-tui find-client  --email ann@example.com --json
accountantws-tui export-files --email ann@example.com --year 2024 \
    --category personal --category business --kind fromclient --kind internal --dest ./out --json
```

- stdout carries only the result (one JSON document with `--json`); progress and errors go to stderr (`--quiet` silences progress).
- It never prompts. There is no `--password` flag on purpose.
- Connection and output flags work before or after the command name.
- Exit codes: 0 ok, 1 some files failed (the rest were saved), 2 bad arguments, 3 login failed, 4 not found, 5 server/network error. `accountantws-tui usage` prints a Markdown guide for agents (generated from the commands, so always current; every new command must declare `examples` and an `output_example`). `accountantws-tui exit-codes [--json]` prints this table (no login needed). With `--json`, errors are `{"error": {"code": ..., "message": ..., "exit_code": 4, "exit_code_name": "not_found"}}`.

## Adding a feature (a new page)

1. If it needs server data, add a method to a class in `api/` (or a new class there).
2. Put the logic in `domain/` as a class that takes the API objects it needs.
3. Create `ui/pages/<name>_page.py`: subclass `Page`, set `slug` and `title`, build widgets in `compose`.
4. Add it to `ui/pages/registry.py` (`default_pages`). It appears in the sidebar automatically.
5. If the page needs a new service, add it to `services.py` (`Services.build`).

## Redaction

Downloaded files are redacted before they are saved: names, SSN/ITIN, addresses, bank details, dates of birth, phone numbers, emails,
government IDs, IRS PINs, health IDs and barcodes (EIN optional). It works on PDFs (text and scanned), images and Office files, using fixed
rules, so the same input always gives the same output and the same value always gets the same token (`[SSN-KTBHRQZD]`) in every file.

- The key that makes tokens unlinkable to the real values is created on first use in `~/.config/accountantws_tui/redaction.key` (owner-only),
  or taken from `ACCOUNTANTWS_REDACTION_KEY`. If it is lost, new tokens will differ from old ones.
- Every saved file ends up in a `redacted/` or an `unredacted/` folder (the last folder of its path). A file that cannot be redacted is kept untouched in `unredacted/` (owner-only: permission bits on macOS and Linux, an access list on Windows) so you can redact it by hand, and is reported by name and path (TUI) or under `unredactable` (CLI, exit code 6). Nothing unredacted is ever written to a `redacted/` folder.
- Tax forms (Form 1040 and similar) are handled specifically: filled-in form fields, digits printed one per box, and labels above values. Tested with the IRS Form 1040 filled in three ways (fillable, flattened, scanned); see `tests/test_redaction_1040.py`.
- Needs `tesseract` installed for scans and pictures (see "Setup on a new machine"; `TESSERACT_CMD` points to it if it is not on the PATH).
- Measure how well it works: `.venv/bin/python benchmarks/redaction_recall.py -v` (synthetic data).
