# EasyFit Pricing

An offline Windows 11 desktop app that tells a clothing shop what to charge for each item today.
The owner enters only the item name, arrival date, number of pieces, arrival price and the pieces
sold each day; every price is calculated from those.

## Pricing rules

- Prices move in ₱25 steps. After each selling day the suggested price is
  `arrival_price × pieces_left ÷ initial_inventory`. When the current price is at least ₱25 above
  it, the price drops one step. The comparison uses exact integer math:
  `(current_price - 25) * initial_inventory >= arrival_price * (initial_inventory - sold_to_date)`.
- If a price has been held for 3 selling days, it drops one step anyway.
- After 2 selling days at ₱25, the price makes its last drop to ₱10 and stays there.
- Sundays are closed. Sunday dates are rejected or moved to Monday, and Saturday is followed directly by Monday.
- A restock of an existing item is a new batch. It waits until the previous batch sells out or is closed,
  then starts at its own arrival price. Until then its planned date is after the old stock reaches ₱10.
- **Close arrival** ends a batch that still has pieces left. The leftovers stay on record and never count as sold,
  and the restock starts the next selling day. It can be reopened until the newer batch has sales.
- Days with no entry count as 0 sold. Items whose latest batch sold out or was closed more than 60 days ago are hidden
  from the price screens and sheets. Inventory & sales keeps showing them.

## Requirements

- Windows 10/11 with the Microsoft Edge WebView2 runtime (included with Windows 11)
- Python 3.11 or newer

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
```

## Running

| Command | What it does |
| --- | --- |
| `python main.py` | Desktop app (pywebview window, minimum 1080×640) |
| `python main.py --serve --db tmp_demo.db` | Same UI in a browser at `http://127.0.0.1:8765` (loopback only) |
| `python main.py --debug` | Desktop app with developer tools |
| `pytest -v` | Test suite |

By default, data is stored in `%LOCALAPPDATA%\EasyFit Pricing\easyfit.db` (on a Mac, `~/Library/Application Support/EasyFit Pricing`). Use `--db <path>` to choose another file.

Only one copy of the app can have a given database open. Opening it again brings the existing window
to the front instead of starting a second copy.

## Screens

Ctrl+1 to Ctrl+8 switch screens, and Ctrl+S saves on Daily sales.

1. **Daily sales**: enter pieces sold for a date, with live prices and the remaining stock.
2. **Items**: add arrivals and restocks, rename an item, correct sales, close an arrival with pieces left, and delete the newest batch or a whole item.
   Each arrival can also record what it cost and which bale it came from. Both are optional records
   and never change a price.
3. **Pricing calendar**: a forecast of upcoming prices and the history of the last 30 selling days.
4. **Performance**: one item's price staircase and its daily sales.
5. **3-week history**: 18 selling days of prices for every batch.
6. **Excel report**: a 5-sheet workbook (Price list, Price history, Price outlook, Inventory & sales, Arrival history).
7. **How pricing works**: the rules in plain language.
8. **Inventory & sales**: one row per item with its latest arrival (pieces, sales %, days, suggested price, cost and bale),
   grey once it has sold out or been closed, and the full arrival history of any item.

## Safety and backups

- Every save is all-or-nothing: if any row is invalid, nothing is written.
- On open, the app runs `PRAGMA quick_check`. It also warns if the computer clock has moved backwards
  or jumped more than 14 days.
- A daily backup is kept beside the database in `backups\`, and the last 60 are kept.
  A backup is also taken before every delete, and the last 20 of those are kept.
- When a new version changes how data is stored, the first start backs up the old file
  (`easyfit-pre-upgrade-v<version>-…`) before updating it. The last 20 of those are kept.
- **Export backup** and **Restore backup** are in the sidebar. A restored file is integrity-checked first,
  and the current database is backed up before it is replaced.
- A log is kept in `logs\easyfit.log` beside the database (about 1 MB, plus 3 older files).
  Look there first if something goes wrong.

## Building the installer

Needs the `.venv` above, PyInstaller and [Inno Setup 6](https://jrsoftware.org/isinfo.php):

```powershell
.venv\Scripts\pip install -r requirements-build.txt
winget install --id JRSoftware.InnoSetup -e --source winget --scope user
powershell -ExecutionPolicy Bypass -File packaging\build.ps1
```

The script runs the tests, builds the app into `dist\EasyFit Pricing\`, and then makes
`dist\EasyFit Pricing Setup <version>.exe`. Without Inno Setup it stops after the app folder.
The version comes from `APP_VERSION` in `main.py`; raise it before each release.

What the installer does:

- Installs for the current Windows user only, into `%LOCALAPPDATA%\Programs\EasyFit Pricing`.
  No administrator password is needed.
- Adds a Start menu shortcut and, by default, a desktop shortcut.
- Refuses to run while the app is open, and asks for it to be closed first.
- Running a newer installer updates the app in place.
- Uninstalling (Settings → Apps) removes the program but keeps the data folder
  `%LOCALAPPDATA%\EasyFit Pricing`, so reinstalling picks the data up again.

## Building on a Mac (test builds)

The app also runs on macOS 11 or newer. A Mac app has to be built on a Mac:

1. Install Python 3.11 or newer from [python.org](https://www.python.org/downloads/macos/).
2. Get the code (`git clone`, or copy the folder without its `.venv`).
3. In Terminal, in the project folder:

   ```bash
   bash packaging/build_mac.sh --install
   ```

The first run creates `.venv` and installs the requirements, so it needs internet once. It then runs the tests,
builds `dist/EasyFit Pricing.app` and a zip of it, and copies the app into Applications.
An app built on the same Mac opens normally. A copy brought from another Mac is unsigned, so the first time
macOS blocks it: open **System Settings → Privacy & Security** and choose **Open Anyway**.

On a Mac, shortcuts use ⌘ instead of Ctrl, and data is kept in `~/Library/Application Support/EasyFit Pricing`.
**Export backup** on the Mac and **Restore backup** on Windows move the data between them.

## Publishing a release

Ready-made downloads for Windows and both kinds of Mac are built on GitHub
(`.github/workflows/release.yml`) and appear on the repository's **Releases** page. To publish one:

1. Raise `APP_VERSION` in `main.py` and commit.
2. Tag the commit with the same version and push the tag:

   ```powershell
   git tag v1.0.0
   git push origin v1.0.0
   ```

GitHub then runs the tests and builds `EasyFit-Pricing-<version>-Windows-Setup.exe`,
`EasyFit-Pricing-<version>-Mac-AppleSilicon.zip` and `EasyFit-Pricing-<version>-Mac-Intel.zip`.
It publishes them with the install notes from `packaging/release-notes.md`. If a build fails, nothing is published.

## Installing on the shop computer

1. Copy `EasyFit Pricing Setup <version>.exe` to a USB stick and run it on the shop computer. No internet is needed;
   Windows 11 already includes WebView2.
2. The installer is not code-signed, so Windows may show "Windows protected your PC". Choose
   **More info → Run anyway**. Antivirus software may also scan the app on its first start, which can take a few seconds.
3. Use **Export backup** regularly to save a copy on a USB stick or a cloud-synced folder. The automatic
   backups are on the same disk as the data and won't help if the computer itself fails.
4. To update, run the newer installer. Items, sales and backups are kept.

## Project layout

| Path | Role |
| --- | --- |
| `pricing.py` | Pure pricing, replay and projection engine |
| `storage.py` | SQLite schema, migrations, validation, backups |
| `reports.py` | Excel workbook builder (openpyxl) |
| `api.py` | JSON API used by the window and by `--serve` |
| `main.py` | Launcher: window or `--serve`, logging, one copy per database |
| `packaging/` | Build script, PyInstaller recipe, Inno Setup script and app icon (`make_icon.py` redraws it) |
| `web/` | Plain HTML, CSS and JS modules; works fully offline under a strict CSP |
| `web/fonts/` | Inter, bundled locally (SIL Open Font License, see `OFL-Inter.txt`) |
| `design-system/` | Design system v3 ("Clean and quiet") tokens and components the UI is built on |
| `tests/` | pytest suite |
