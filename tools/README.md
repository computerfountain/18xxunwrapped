# 18xx Unwrapped build tools

The live site (`index.html` at the repo root) is a passcode screen plus the whole site encrypted with
AES-256-GCM (key from PBKDF2-SHA256, 600,000 rounds). The passcode is never stored in this repo.
Board photos live in `assets.enc`, encrypted with the same passcode.

## Adding a game night

1. Start from the latest workbook (`18xx_Score_Tracker_NN.xlsx`).
2. Write the results as JSON:

   ```json
   {"date": "2026-12-20", "title": "1846: Race for Midwest", "season": 0, "complete": true,
    "results": [{"player": "Jake", "worth": 9100, "company": "PRR", "forced": 0}]}
   ```

   The game title must match a title on the Game Setup tab so starting capital and growth numbers fill in.
   New player names are added to the roster automatically.

3. Update the workbook (writes the next version, recalculated):

   ```
   python3 tools/add_game.py 18xx_Score_Tracker_NN.xlsx game.json 18xx_Score_Tracker_NN+1.xlsx
   ```

4. Optional board photo: `XU_PASS=... python3 tools/build.py photo G-006 board.jpg`
5. Rebuild the site: `XU_PASS=... python3 tools/build.py site 18xx_Score_Tracker_NN+1.xlsx`
6. Commit and push `index.html` (and `tools/assets.enc` if a photo was added). GitHub Pages redeploys in about a minute.

## Files

- `build.py`: workbook to encrypted site; also stores board photos.
- `add_game.py`: adds a game to the workbook's input cells and recalculates via LibreOffice
  (needs a LibreOffice `recalc.py`; set `XLSX_RECALC` to its path if it isn't found), then writes cached values back so any viewer shows them.
- `xl2html.py`: renders every workbook tab as an HTML grid for the Excel view.
- `template.html`: the site page (Stylized + Excel views) with data placeholders.
- `gate.html`: the passcode screen, with a pure-JS decryption fallback for plain-http pages.
- `assets.enc`: encrypted board photos, keyed by game ID.

Each roster player has a Division (Start Here, column B). `build.py` leaves the divisions in `HIDE_DIVISIONS`
(Imaginary Team) out of the Stylized view; the Excel view shows the workbook as it is. New players get a division
automatically in `add_game.py` (from the result's `division`, else their table-mates' division).
