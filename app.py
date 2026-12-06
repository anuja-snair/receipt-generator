"""Shop billing - sales and purchase bills on SQLite.

Run:  python app.py   then open http://127.0.0.1:5000
All amounts are stored in paise (integers).
"""
import os
import shutil
import sqlite3
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP

from flask import Flask, g, jsonify, redirect, render_template, request, url_for, abort

BASE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE, "billing.db")
BACKUP_DIR = os.path.join(BASE, "backups")

app = Flask(__name__)


# ---------------------------------------------------------------- database
def db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


@app.teardown_appcontext
def close_db(_exc):
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


def init_db():
    fresh = not os.path.exists(DB_PATH)
    if fresh:
        conn = sqlite3.connect(DB_PATH)
        with open(os.path.join(BASE, "schema.sql"), encoding="utf-8") as f:
            conn.executescript(f.read())
        conn.commit()
        conn.close()
    else:
        daily_backup()
        migrate()


def migrate():
    """Upgrade a database made by an older version of this program."""
    conn = sqlite3.connect(DB_PATH)
    cols = [r[1] for r in conn.execute("PRAGMA table_info(item)")]
    if "gst_mode" not in cols:
        conn.execute("ALTER TABLE item ADD COLUMN gst_mode TEXT NOT NULL DEFAULT 'clothing'")
    # allow the same item name with different rates
    conn.execute("DROP INDEX IF EXISTS idx_item_name_size")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_item_variant ON item(name, IFNULL(size, ''), sale_rate)")
    conn.commit()
    conn.close()


def daily_backup():
    """Keep one copy of the database per day in backups/ (last 60 kept)."""
    os.makedirs(BACKUP_DIR, exist_ok=True)
    target = os.path.join(BACKUP_DIR, f"billing-{date.today().isoformat()}.db")
    if not os.path.exists(target):
        src = sqlite3.connect(DB_PATH)
        dst = sqlite3.connect(target)
        src.backup(dst)
        dst.close()
        src.close()
    old = sorted(f for f in os.listdir(BACKUP_DIR) if f.endswith(".db"))
    for f in old[:-60]:
        os.remove(os.path.join(BACKUP_DIR, f))


# ---------------------------------------------------------------- money helpers
class BadNumber(ValueError):
    pass


def num(value, what="number") -> Decimal:
    """Read a typed number; ignore commas/spaces; raise BadNumber with a clear message."""
    if value in (None, ""):
        return Decimal(0)
    text = str(value).replace(",", "").replace(" ", "").replace("₹", "")
    try:
        d = Decimal(text)
    except Exception:
        raise BadNumber(f"'{value}' is not a valid {what}")
    if not d.is_finite() or d < 0:
        raise BadNumber(f"'{value}' is not a valid {what}")
    return d


def to_paise(value, what="amount") -> int:
    return int((num(value, what) * 100).quantize(Decimal("1"), ROUND_HALF_UP))


def rs(paise) -> str:
    paise = int(paise or 0)
    sign = "-" if paise < 0 else ""
    paise = abs(paise)
    return f"{sign}{paise // 100}.{paise % 100:02d}"


def qty_fmt(q) -> str:
    q = float(q or 0)
    return str(int(q)) if q == int(q) else f"{q:g}"


app.jinja_env.filters["rs"] = rs
app.jinja_env.filters["qty"] = qty_fmt


ONES = ["", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten",
        "Eleven", "Twelve", "Thirteen", "Fourteen", "Fifteen", "Sixteen", "Seventeen",
        "Eighteen", "Nineteen"]
TENS = ["", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy", "Eighty", "Ninety"]


def _two(n):
    return ONES[n] if n < 20 else (TENS[n // 10] + (" " + ONES[n % 10] if n % 10 else ""))


def _three(n):
    h, r = divmod(n, 100)
    out = []
    if h:
        out.append(ONES[h] + " Hundred")
    if r:
        out.append(("And " if h else "") + _two(r))
    return " ".join(out)


def amount_in_words(paise: int) -> str:
    """Indian numbering: 2021 -> 'Two Thousand And Twenty One Rupees Only'."""
    rupees = abs(int(paise)) // 100
    if rupees == 0:
        return "Zero Rupees Only"
    parts = []
    crore, rupees = divmod(rupees, 10**7)
    lakh, rupees = divmod(rupees, 10**5)
    thousand, rest = divmod(rupees, 1000)
    if crore:
        parts.append(_three(crore) + " Crore")
    if lakh:
        parts.append(_two(lakh) + " Lakh")
    if thousand:
        parts.append(_two(thousand) + " Thousand")
    if rest:
        if parts and rest < 100:
            parts.append("And " + _two(rest))
        else:
            parts.append(_three(rest))
    return " ".join(parts) + " Rupees Only"


app.jinja_env.filters["words"] = amount_in_words


# Readymade garments (GST 2.0, from 22 Sep 2025): sale value per piece up to
# Rs 2,500 -> 5%, above Rs 2,500 -> 18%. Change these if the law changes.
CLOTHING_LIMIT_PAISE = 250000
CLOTHING_LOW_RATE = 5
CLOTHING_HIGH_RATE = 18


def clothing_gst_rate(taxable_paise: int, qty: float) -> float:
    if not qty:
        return CLOTHING_LOW_RATE
    per_piece = taxable_paise / qty
    return CLOTHING_LOW_RATE if per_piece <= CLOTHING_LIMIT_PAISE else CLOTHING_HIGH_RATE


app.jinja_env.globals["CLOTHING"] = [CLOTHING_LIMIT_PAISE, CLOTHING_LOW_RATE, CLOTHING_HIGH_RATE]


def fin_year(d: str) -> str:
    dt = datetime.strptime(d, "%Y-%m-%d")
    start = dt.year if dt.month >= 4 else dt.year - 1
    return f"{start}-{str(start + 1)[2:]}"


# ---------------------------------------------------------------- GST calculation
def calc_bill(lines, interstate: bool):
    """lines: list of dicts with rate, qty, discount (rupees) and gst_rate.
    Returns computed lines (paise) and totals. Mirrored in static/bill.js."""
    out, tot = [], dict(amount=0, discount=0, taxable=0, cgst=0, sgst=0, igst=0, net=0)
    for ln in lines:
        label = (ln.get("item_name") or "item").strip()
        rate = to_paise(ln.get("rate"), f"rate for {label}")
        qty = float(num(ln.get("qty"), f"quantity for {label}"))
        disc = to_paise(ln.get("discount"), f"discount for {label}")
        amount = int((Decimal(rate) * Decimal(str(qty))).quantize(Decimal("1"), ROUND_HALF_UP))
        taxable = amount - disc
        if ln.get("gst_mode", "clothing") == "clothing":
            gst = clothing_gst_rate(taxable, qty)
        else:
            gst = float(num(ln.get("gst_rate"), f"GST % for {label}"))
        tax = int((Decimal(taxable) * Decimal(str(gst)) / 100).quantize(Decimal("1"), ROUND_HALF_UP))
        if interstate:
            cgst = sgst = 0
            igst = tax
        else:
            cgst = tax // 2
            sgst = tax - cgst
            igst = 0
        net = taxable + tax
        out.append(dict(ln, rate_p=rate, qty=qty, disc_p=disc, gst_rate=gst, amount=amount,
                        taxable=taxable, cgst=cgst, sgst=sgst, igst=igst, net=net))
        for k, v in (("amount", amount), ("discount", disc), ("taxable", taxable),
                     ("cgst", cgst), ("sgst", sgst), ("igst", igst), ("net", net)):
            tot[k] += v
    grand = int((Decimal(tot["net"]) / 100).quantize(Decimal("1"), ROUND_HALF_UP)) * 100
    tot["round_off"] = grand - tot["net"]
    tot["grand"] = grand
    return out, tot


# ---------------------------------------------------------------- pages
@app.route("/")
def home():
    return redirect(url_for("new_bill", bill_type="sale"))


def shop():
    return db().execute("SELECT * FROM shop WHERE id = 1").fetchone()


def next_bill_no(bill_type, fy):
    row = db().execute("SELECT MAX(bill_no) FROM bill WHERE bill_type=? AND fin_year=?",
                       (bill_type, fy)).fetchone()
    return (row[0] or 0) + 1


def lookups():
    items = db().execute(
        "SELECT i.*, c.name AS category FROM item i LEFT JOIN category c ON c.id=i.category_id "
        "WHERE i.active=1 ORDER BY i.name, i.size").fetchall()
    parties = db().execute("SELECT * FROM party ORDER BY name").fetchall()
    return [dict(r) for r in items], [dict(r) for r in parties]


@app.route("/bill/new/<bill_type>")
def new_bill(bill_type):
    if bill_type not in ("sale", "purchase"):
        abort(404)
    today = date.today().isoformat()
    items, parties = lookups()
    return render_template("bill_form.html", bill_type=bill_type, bill=None, lines=[],
                           bill_no=next_bill_no(bill_type, fin_year(today)), today=today,
                           items=items, parties=parties, shop=shop())


@app.route("/bill/<int:bill_id>/edit")
def edit_bill(bill_id):
    bill = db().execute("SELECT * FROM bill WHERE id=?", (bill_id,)).fetchone() or abort(404)
    lines = db().execute("SELECT * FROM bill_line WHERE bill_id=? ORDER BY sl_no", (bill_id,)).fetchall()
    items, parties = lookups()
    return render_template("bill_form.html", bill_type=bill["bill_type"], bill=dict(bill),
                           lines=[dict(l) for l in lines], bill_no=bill["bill_no"],
                           today=bill["bill_date"], items=items, parties=parties, shop=shop())


@app.route("/api/bill", methods=["POST"])
def save_bill():
    data = request.get_json(force=True)
    bill_type = data.get("bill_type")
    if bill_type not in ("sale", "purchase"):
        return jsonify(error="Bad bill type"), 400
    bill_date = data.get("bill_date") or date.today().isoformat()
    party_name = (data.get("party_name") or "").strip()
    if not party_name:
        return jsonify(error="Enter the customer / supplier name"), 400
    try:
        lines = [l for l in data.get("lines", [])
                 if (l.get("item_name") or "").strip() and num(l.get("qty"), "quantity")]
        if not lines:
            return jsonify(error="Add at least one item with a quantity"), 400
        calc_bill(lines, bool(data.get("is_interstate")))   # check every number before saving
    except BadNumber as e:
        return jsonify(error=f"Please correct: {e}"), 400

    conn = db()
    party_place = (data.get("party_place") or "").strip()
    party_gstin = (data.get("party_gstin") or "").strip().upper()
    party = conn.execute("SELECT * FROM party WHERE name=? AND IFNULL(place,'')=?",
                         (party_name, party_place)).fetchone()
    if party:
        party_id = party["id"]
        if party_gstin and party_gstin != (party["gstin"] or ""):
            conn.execute("UPDATE party SET gstin=? WHERE id=?", (party_gstin, party_id))
    else:
        ptype = "customer" if bill_type == "sale" else "supplier"
        party_id = conn.execute(
            "INSERT INTO party (name, place, gstin, party_type) VALUES (?,?,?,?)",
            (party_name, party_place, party_gstin, ptype)).lastrowid

    interstate = bool(data.get("is_interstate"))
    calc, tot = calc_bill(lines, interstate)
    fy = fin_year(bill_date)
    bill_id = data.get("id")

    try:
        if bill_id:
            conn.execute("DELETE FROM bill_line WHERE bill_id=?", (bill_id,))
            conn.execute(
                """UPDATE bill SET bill_date=?, fin_year=?, supplier_bill_no=?, party_id=?, party_name=?,
                   party_place=?, party_gstin=?, is_interstate=?, taxable_total=?, discount_total=?,
                   cgst_total=?, sgst_total=?, igst_total=?, round_off=?, grand_total=?, payment_mode=?
                   WHERE id=?""",
                (bill_date, fy, data.get("supplier_bill_no"), party_id, party_name, party_place,
                 party_gstin, int(interstate), tot["taxable"], tot["discount"], tot["cgst"],
                 tot["sgst"], tot["igst"], tot["round_off"], tot["grand"],
                 data.get("payment_mode") or "cash", bill_id))
        else:
            bill_no = int(data.get("bill_no") or next_bill_no(bill_type, fy))
            bill_id = conn.execute(
                """INSERT INTO bill (bill_type, fin_year, bill_no, supplier_bill_no, bill_date, party_id,
                   party_name, party_place, party_gstin, is_interstate, taxable_total, discount_total,
                   cgst_total, sgst_total, igst_total, round_off, grand_total, payment_mode)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (bill_type, fy, bill_no, data.get("supplier_bill_no"), bill_date, party_id,
                 party_name, party_place, party_gstin, int(interstate), tot["taxable"],
                 tot["discount"], tot["cgst"], tot["sgst"], tot["igst"], tot["round_off"],
                 tot["grand"], data.get("payment_mode") or "cash")).lastrowid

        for i, ln in enumerate(calc, 1):
            name = ln["item_name"].strip().upper()
            size = (ln.get("size") or "").strip()
            col = "sale_rate" if bill_type == "sale" else "purchase_rate"
            # Which item entry is this? 1) the entry picked from the list, 2) an entry with
            # this name, size and rate, 3) any entry with this name and size, 4) a new item.
            item = None
            if ln.get("item_id"):
                item = conn.execute("SELECT id FROM item WHERE id=? AND name=? AND IFNULL(size,'')=?",
                                    (ln["item_id"], name, size)).fetchone()
            if not item:
                item = conn.execute(f"SELECT id FROM item WHERE name=? AND IFNULL(size,'')=? AND {col}=? "
                                    "ORDER BY active DESC, id LIMIT 1", (name, size, ln["rate_p"])).fetchone()
            if not item:
                item = conn.execute("SELECT id FROM item WHERE name=? AND IFNULL(size,'')=? "
                                    "ORDER BY active DESC, id LIMIT 1", (name, size)).fetchone()
            if item:
                item_id = item["id"]   # rates saved on the Items page are never changed by a bill
            else:  # new product typed on the bill: add it to the item list
                item_id = conn.execute(
                    "INSERT INTO item (name, size, hsn, unit, gst_mode, gst_rate, sale_rate, purchase_rate) "
                    "VALUES (?,?,?,?,?,?,?,?)",
                    (name, (ln.get("size") or "").strip() or None, ln.get("hsn"),
                     ln.get("unit") or "Pcs", ln.get("gst_mode") or "clothing", ln["gst_rate"],
                     ln["rate_p"] if bill_type == "sale" else 0,
                     ln["rate_p"] if bill_type == "purchase" else 0)).lastrowid
            conn.execute(
                """INSERT INTO bill_line (bill_id, sl_no, item_id, item_name, size, hsn, unit, gst_rate, rate,
                   qty, amount, discount, taxable, cgst, sgst, igst, net_amount)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (bill_id, i, item_id, name, (ln.get("size") or "").strip() or None, ln.get("hsn"), ln.get("unit") or "Pcs", ln["gst_rate"],
                 ln["rate_p"], ln["qty"], ln["amount"], ln["disc_p"], ln["taxable"], ln["cgst"],
                 ln["sgst"], ln["igst"], ln["net"]))
        conn.commit()
    except sqlite3.IntegrityError:
        conn.rollback()
        return jsonify(error="That bill number is already used for this year"), 400
    return jsonify(id=bill_id, print_url=url_for("print_bill", bill_id=bill_id))


@app.route("/bill/<int:bill_id>/print")
def print_bill(bill_id):
    bill = db().execute("SELECT * FROM bill WHERE id=?", (bill_id,)).fetchone() or abort(404)
    lines = db().execute("SELECT * FROM bill_line WHERE bill_id=? ORDER BY sl_no", (bill_id,)).fetchall()
    party = db().execute("SELECT * FROM party WHERE id=?", (bill["party_id"],)).fetchone()
    return render_template("bill_print.html", bill=bill, lines=lines, shop=shop(), party=party,
                           auto=request.args.get("auto") == "1")


@app.route("/bill/<int:bill_id>/cancel", methods=["POST"])
def cancel_bill(bill_id):
    db().execute("UPDATE bill SET cancelled = 1 - cancelled WHERE id=?", (bill_id,))
    db().commit()
    return redirect(request.referrer or url_for("bills"))


@app.route("/bills")
def bills():
    bill_type = request.args.get("type", "sale")
    q = request.args.get("q", "").strip()
    d1 = request.args.get("from") or date.today().replace(day=1).isoformat()
    d2 = request.args.get("to") or date.today().isoformat()
    sql = "SELECT * FROM bill WHERE bill_type=? AND bill_date BETWEEN ? AND ?"
    args = [bill_type, d1, d2]
    if q:
        sql += " AND (party_name LIKE ? OR CAST(bill_no AS TEXT)=? OR supplier_bill_no=?)"
        args += [f"%{q}%", q, q]
    rows = db().execute(sql + " ORDER BY bill_date DESC, bill_no DESC", args).fetchall()
    total = sum(r["grand_total"] for r in rows if not r["cancelled"])
    return render_template("bills.html", rows=rows, bill_type=bill_type, q=q, d1=d1, d2=d2, total=total)


@app.route("/items", methods=["GET", "POST"])
def items():
    conn = db()
    if request.method == "POST":
        f = request.form
        try:
            return _save_item(conn, f)
        except BadNumber as e:
            return f"Please correct: {e}. <a href='javascript:history.back()'>Go back</a>", 400
    return _items_page(conn)


def _save_item(conn, f):
    if True:  # keeps the original indentation
        if f.get("new_category"):
            conn.execute("INSERT OR IGNORE INTO category (name) VALUES (?)", (f["new_category"].strip(),))
        else:
            vals = (f["name"].strip().upper(), f.get("category_id") or None, f.get("size", "").strip() or None,
                    f.get("hsn", "").strip() or None, f.get("unit") or "Pcs",
                    "fixed" if f.get("gst_mode") == "fixed" else "clothing", float(num(f.get("gst_rate"), "GST %")),
                    to_paise(f.get("sale_rate"), "sale rate"), to_paise(f.get("purchase_rate"), "purchase rate"),
                    float(num(f.get("opening_stock"), "opening stock")), 1 if f.get("active") else 0)
            try:
                if f.get("id"):
                    conn.execute("""UPDATE item SET name=?, category_id=?, size=?, hsn=?, unit=?, gst_mode=?, gst_rate=?,
                                    sale_rate=?, purchase_rate=?, opening_stock=?, active=? WHERE id=?""",
                                 vals + (f["id"],))
                else:
                    conn.execute("""INSERT INTO item (name, category_id, size, hsn, unit, gst_mode, gst_rate, sale_rate,
                                    purchase_rate, opening_stock, active) VALUES (?,?,?,?,?,?,?,?,?,?,?)""", vals)
            except sqlite3.IntegrityError:
                return "An item with this name, size and sale rate already exists. <a href='/items'>Back</a>", 400
        conn.commit()
        return redirect(url_for("items"))


def _items_page(conn):
    rows = conn.execute("""SELECT i.*, c.name AS category, s.in_stock FROM item i
                           LEFT JOIN category c ON c.id=i.category_id LEFT JOIN stock s ON s.id=i.id
                           ORDER BY c.name, i.name, i.size""").fetchall()
    cats = conn.execute("SELECT * FROM category ORDER BY name").fetchall()
    edit = None
    if request.args.get("edit"):
        edit = conn.execute("SELECT * FROM item WHERE id=?", (request.args["edit"],)).fetchone()
    return render_template("items.html", rows=rows, cats=cats, edit=edit)


@app.errorhandler(500)
def server_error(e):
    if request.path.startswith("/api/"):
        return jsonify(error="Something went wrong while saving. Nothing was saved. Check the numbers and try again."), 500
    return "Something went wrong. <a href='javascript:history.back()'>Go back</a>", 500


@app.route("/parties", methods=["GET", "POST"])
def parties():
    conn = db()
    if request.method == "POST":
        f = request.form
        vals = (f["name"].strip(), f.get("place", "").strip(), f.get("address", "").strip(),
                f.get("phone", "").strip(), f.get("gstin", "").strip().upper(),
                f.get("state_code", "32").strip() or "32", f.get("party_type", "customer"))
        if f.get("id"):
            conn.execute("""UPDATE party SET name=?, place=?, address=?, phone=?, gstin=?, state_code=?,
                            party_type=? WHERE id=?""", vals + (f["id"],))
        else:
            conn.execute("""INSERT INTO party (name, place, address, phone, gstin, state_code, party_type)
                            VALUES (?,?,?,?,?,?,?)""", vals)
        conn.commit()
        return redirect(url_for("parties"))
    rows = conn.execute("SELECT * FROM party ORDER BY name").fetchall()
    edit = None
    if request.args.get("edit"):
        edit = conn.execute("SELECT * FROM party WHERE id=?", (request.args["edit"],)).fetchone()
    return render_template("parties.html", rows=rows, edit=edit)


@app.route("/reports")
def reports():
    conn = db()
    d1 = request.args.get("from") or date.today().replace(day=1).isoformat()
    d2 = request.args.get("to") or date.today().isoformat()
    daily = conn.execute("""SELECT bill_date,
            SUM(CASE WHEN bill_type='sale' THEN grand_total ELSE 0 END) AS sales,
            SUM(CASE WHEN bill_type='purchase' THEN grand_total ELSE 0 END) AS purchases,
            SUM(CASE WHEN bill_type='sale' THEN 1 ELSE 0 END) AS n_sales
            FROM bill WHERE cancelled=0 AND bill_date BETWEEN ? AND ?
            GROUP BY bill_date ORDER BY bill_date""", (d1, d2)).fetchall()
    gst = conn.execute("""SELECT b.bill_type, l.gst_rate, SUM(l.taxable) taxable, SUM(l.cgst) cgst,
            SUM(l.sgst) sgst, SUM(l.igst) igst FROM bill b JOIN bill_line l ON l.bill_id=b.id
            WHERE b.cancelled=0 AND b.bill_date BETWEEN ? AND ?
            GROUP BY b.bill_type, l.gst_rate ORDER BY b.bill_type DESC, l.gst_rate""", (d1, d2)).fetchall()
    top = conn.execute("""SELECT l.item_name, SUM(l.qty) qty, SUM(l.net_amount) amt FROM bill b
            JOIN bill_line l ON l.bill_id=b.id WHERE b.cancelled=0 AND b.bill_type='sale'
            AND b.bill_date BETWEEN ? AND ? GROUP BY l.item_name ORDER BY amt DESC LIMIT 15""",
                       (d1, d2)).fetchall()
    tax = {t: {"taxable": 0, "tax": 0} for t in ("sale", "purchase")}
    for r in gst:
        tax[r["bill_type"]]["taxable"] += r["taxable"]
        tax[r["bill_type"]]["tax"] += r["cgst"] + r["sgst"] + r["igst"]
    return render_template("reports.html", d1=d1, d2=d2, daily=daily, gst=gst, top=top, tax=tax)


@app.route("/settings", methods=["GET", "POST"])
def settings():
    if request.method == "POST":
        f = request.form
        db().execute("""UPDATE shop SET name=?, address1=?, address2=?, address3=?, gstin=?, state_code=?
                        WHERE id=1""", (f["name"], f["address1"], f["address2"], f["address3"],
                                        f["gstin"].upper(), f["state_code"]))
        db().commit()
        return redirect(url_for("settings"))
    return render_template("settings.html", shop=shop(), db_path=DB_PATH, backup_dir=BACKUP_DIR)


if __name__ == "__main__":
    init_db()
    import webbrowser, threading
    threading.Timer(1.0, lambda: webbrowser.open("http://127.0.0.1:5000")).start()
    app.run(host="127.0.0.1", port=5000, debug=False)
