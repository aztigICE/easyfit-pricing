## What's new in 1.1.0

- Each arrival can record its **Cost** (whole pesos) and the **Bale** it came from. Both are optional and never change a price.
  Once a bale name has been used, the Bale box offers it again.
- Existing arrivals start with both empty. The Items page shows how many have no cost or bale yet, with a **Fill in** link.
  Filling them in is never required, and **Cost and bale** in each item's menu edits them later.
- A new **Inventory & sales** screen shows each item's latest arrival: pieces, what sold, what is left, days on sale,
  suggested price, cost and bale. Rows turn grey once an arrival has sold out or been closed. Choose an item to see all its arrivals.
- The Excel report has two new coloured sheets, **Inventory & sales** and **Arrival history**, after the three price sheets.
- **Close arrival** (in each item's menu on Items) ends an arrival that still has pieces left. The leftovers stay on record,
  never as sold, and a waiting restock goes on sale the next selling day. **Reopen** undoes it until the restock has sales.
- The first start of 1.1.0 saves a backup of your data (in the `backups` folder, named `easyfit-pre-upgrade-v3-…`)
  and then adds the new empty fields. Nothing else in your data changes.

## Downloads

| Computer | File |
| --- | --- |
| Windows 10 or 11 | `EasyFit-Pricing-<version>-Windows-Setup.exe` |
| Mac with Apple silicon (M1 or newer) | `EasyFit-Pricing-<version>-Mac-AppleSilicon.zip` |
| Mac with an Intel chip | `EasyFit-Pricing-<version>-Mac-Intel.zip` |

To check which chip a Mac has, open the Apple menu → **About This Mac** and look at **Chip** (Apple M…) or **Processor** (Intel).

## Windows

1. Run the setup file. No administrator password is needed.
2. These builds are not code-signed, so Windows may say "Windows protected your PC". Choose **More info → Run anyway**.
3. The app appears in the Start menu and on the desktop. Running a newer setup later updates it and keeps all data.

Data is kept in `%LOCALAPPDATA%\EasyFit Pricing`. Uninstalling the app keeps it.

## Mac (macOS 11 or newer)

1. Double-click the zip to unpack it, then drag **EasyFit Pricing** into **Applications**.
2. Open it. Because the app is not signed by Apple, macOS blocks it the first time.
   Open **System Settings → Privacy & Security**, scroll down, and choose **Open Anyway** next to EasyFit Pricing.
3. After that it opens normally.

Data is kept in `~/Library/Application Support/EasyFit Pricing`.

## Moving data between computers

Use **Export backup** on one computer and **Restore backup** on the other. Backups work between Windows and Mac.
