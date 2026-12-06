# Shop billing (sales + purchase)

A small billing program for one shop computer. It uses Python + Flask, keeps all data in
one SQLite file (`billing.db`), and shows its screens in the web browser.

## First-time setup (Windows)

1. Install Python 3.10 or newer from https://www.python.org/downloads/
   During install, tick **"Add python.exe to PATH"**.
2. Unzip this folder somewhere permanent, e.g. `D:\Billing`.
3. Double-click **`start-billing.bat`**. The first time, it installs Flask (needs internet once).
   The browser opens at http://127.0.0.1:5000. Keep the black window open while billing.
4. Open **Settings** and enter your shop name, address and GSTIN (they start as placeholders).
5. Open **Items & stock** and add your products, categories, sizes, rates and opening stock.

On Linux/macOS: `pip install -r requirements.txt` then `python3 app.py`.

## Daily use

| Key | What it does |
|---|---|
| F2 / F3 | New sale bill / new purchase bill |
| Type a few letters + pick | Choose a customer or item from the list (rate, GST, unit fill in) |
| Enter | Next box. After **Qty**, it starts a new line. Enter on an empty item line → finish |
| Ctrl+S | Save |
| Ctrl+Enter | Save and print. After printing, a new bill opens |

- A new customer, supplier or item typed on a bill is saved automatically for next time.
- Bill numbers run separately for sales and purchases and restart each financial year (1 April).
- Bills are **cancelled, not deleted**, so numbering has no gaps. Cancelled bills don't count in
  reports or stock. They can be restored from the list.
- A customer or supplier with a state code other than 32 (Kerala) is billed with IGST.
  You can also tick **Other state (IGST)** on the bill.

## Your data and backups

- Everything is in `billing.db` in this folder. **Don't delete it.**
- Each day the program starts, it copies the database into `backups\` (the last 60 days are kept).
- Copy the `backups` folder to a pen drive or Google Drive regularly.
- You can open `billing.db` in **DB Browser for SQLite** for your own queries. Amounts are stored
  in **paise** (₹385.00 is stored as 38500).

## Files

- `app.py`: the program (pages, GST calculation, saving)
- `schema.sql`: the database tables, used to create `billing.db` the first time
- `templates/`: the screens and the printed bill layout (`bill_print.html`)
- `static/bill.js`: the bill entry screen (keyboard flow, live totals)

## GST rules used

- Per line: amount = rate × qty, taxable = amount − discount, GST = taxable × GST% (rounded to the paisa).
- **Clothing items (default): the GST % is chosen automatically.** If the taxable value per piece
  (taxable ÷ qty) is up to ₹2,500, the rate is 5%. Above ₹2,500, it is 18%. This is the readymade
  garments rule in force since 22 Sep 2025. If the law changes, edit `CLOTHING_LIMIT_PAISE`,
  `CLOTHING_LOW_RATE` and `CLOTHING_HIGH_RATE` near the top of `app.py`.
- Items that aren't clothing can be set to a **fixed** GST % on the Items page, or per line on the bill.
- Within Kerala, the GST is split into CGST and SGST (any odd paisa goes to SGST). For other states,
  it is all IGST.
- The bill total is rounded to the nearest rupee, and the difference is printed as "Rounded".
