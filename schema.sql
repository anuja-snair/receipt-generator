-- Shop billing database (SQLite)
-- Sales and purchase bills share one table; `bill_type` tells them apart.
-- Money is stored in paise (INTEGER) to avoid floating-point rounding errors.
-- e.g. Rs 385.00 -> 38500

PRAGMA foreign_keys = ON;

-- Shop details printed on the bill header (one row)
CREATE TABLE shop (
    id          INTEGER PRIMARY KEY CHECK (id = 1),
    name        TEXT NOT NULL,
    address1    TEXT,
    address2    TEXT,
    address3    TEXT,
    gstin       TEXT,
    state_code  TEXT NOT NULL DEFAULT '32'      -- 32 = Kerala
);

-- Product groups, so new product lines are easy to add
CREATE TABLE category (
    id    INTEGER PRIMARY KEY,
    name  TEXT NOT NULL UNIQUE                  -- 'Shirts', 'Kids Shirts', ...
);

CREATE TABLE item (
    id              INTEGER PRIMARY KEY,
    name            TEXT NOT NULL,
    category_id     INTEGER REFERENCES category(id),
    size            TEXT,                       -- optional: S/M/L/XL, 28/30/32...
    hsn             TEXT,
    unit            TEXT NOT NULL DEFAULT 'Pcs',
    gst_mode        TEXT NOT NULL DEFAULT 'clothing', -- 'clothing': 5% up to Rs 2500/piece, else 18%
                                                -- 'fixed': always use gst_rate
    gst_rate        REAL NOT NULL DEFAULT 5,    -- percent (used when gst_mode = 'fixed')
    sale_rate       INTEGER NOT NULL DEFAULT 0, -- paise
    purchase_rate   INTEGER NOT NULL DEFAULT 0, -- paise
    opening_stock   REAL NOT NULL DEFAULT 0,
    active          INTEGER NOT NULL DEFAULT 1
);
-- the same name can have several entries with different rates (SHIRT 385, SHIRT 450);
-- only an exact repeat of name + size + sale rate is blocked
CREATE UNIQUE INDEX idx_item_variant ON item(name, IFNULL(size, ''), sale_rate);

-- Customers and suppliers
CREATE TABLE party (
    id          INTEGER PRIMARY KEY,
    name        TEXT NOT NULL,
    place       TEXT,
    address     TEXT,
    phone       TEXT,
    gstin       TEXT,
    state_code  TEXT NOT NULL DEFAULT '32',
    party_type  TEXT NOT NULL CHECK (party_type IN ('customer','supplier','both'))
);

CREATE TABLE bill (
    id              INTEGER PRIMARY KEY,
    bill_type       TEXT NOT NULL CHECK (bill_type IN ('sale','purchase')),
    fin_year        TEXT NOT NULL,              -- '2026-27' (April to March)
    bill_no         INTEGER NOT NULL,           -- your own running number
    supplier_bill_no TEXT,                      -- purchase only: number on supplier's bill
    bill_date       TEXT NOT NULL,              -- ISO 'YYYY-MM-DD'
    party_id        INTEGER REFERENCES party(id),
    party_name      TEXT NOT NULL,              -- copied at billing time, so old bills
    party_place     TEXT,                       -- don't change if the party is edited
    party_gstin     TEXT,
    is_interstate   INTEGER NOT NULL DEFAULT 0, -- 1 -> IGST, 0 -> CGST + SGST
    taxable_total   INTEGER NOT NULL DEFAULT 0, -- paise
    discount_total  INTEGER NOT NULL DEFAULT 0,
    cgst_total      INTEGER NOT NULL DEFAULT 0,
    sgst_total      INTEGER NOT NULL DEFAULT 0,
    igst_total      INTEGER NOT NULL DEFAULT 0,
    round_off       INTEGER NOT NULL DEFAULT 0, -- e.g. -25 for -0.25
    grand_total     INTEGER NOT NULL DEFAULT 0, -- rounded rupees, in paise
    payment_mode    TEXT DEFAULT 'cash',        -- cash / upi / credit
    cancelled       INTEGER NOT NULL DEFAULT 0, -- cancel, never delete
    created_at      TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    UNIQUE (bill_type, fin_year, bill_no)
);

CREATE TABLE bill_line (
    id          INTEGER PRIMARY KEY,
    bill_id     INTEGER NOT NULL REFERENCES bill(id) ON DELETE CASCADE,
    sl_no       INTEGER NOT NULL,
    item_id     INTEGER REFERENCES item(id),
    item_name   TEXT NOT NULL,                  -- copied, like party_name
    size        TEXT,
    hsn         TEXT,
    unit        TEXT,
    gst_rate    REAL NOT NULL,
    rate        INTEGER NOT NULL,               -- paise
    qty         REAL NOT NULL,
    amount      INTEGER NOT NULL,               -- rate * qty
    discount    INTEGER NOT NULL DEFAULT 0,
    taxable     INTEGER NOT NULL,               -- amount - discount
    cgst        INTEGER NOT NULL DEFAULT 0,
    sgst        INTEGER NOT NULL DEFAULT 0,
    igst        INTEGER NOT NULL DEFAULT 0,
    net_amount  INTEGER NOT NULL                -- taxable + taxes
);

CREATE INDEX idx_bill_date  ON bill(bill_type, bill_date);
CREATE INDEX idx_bill_party ON bill(party_id);
CREATE INDEX idx_line_item  ON bill_line(item_id);

-- Current stock = opening + purchased - sold (cancelled bills ignored)
CREATE VIEW stock AS
SELECT  i.id, i.name, i.size, c.name AS category,
        i.opening_stock
        + COALESCE(SUM(CASE WHEN b.bill_type = 'purchase' THEN l.qty END), 0)
        - COALESCE(SUM(CASE WHEN b.bill_type = 'sale'     THEN l.qty END), 0) AS in_stock
FROM item i
LEFT JOIN category  c ON c.id = i.category_id
LEFT JOIN bill_line l ON l.item_id = i.id
LEFT JOIN bill      b ON b.id = l.bill_id AND b.cancelled = 0
GROUP BY i.id;

-- GST summary per month and rate (helps with GSTR-1 / GSTR-3B)
CREATE VIEW gst_summary AS
SELECT  b.bill_type,
        substr(b.bill_date, 1, 7) AS month,
        l.gst_rate,
        SUM(l.taxable) AS taxable,
        SUM(l.cgst)    AS cgst,
        SUM(l.sgst)    AS sgst,
        SUM(l.igst)    AS igst
FROM bill b JOIN bill_line l ON l.bill_id = b.id
WHERE b.cancelled = 0
GROUP BY b.bill_type, month, l.gst_rate;

-- Starting data. These are placeholders: enter your real shop name, address and GSTIN
-- on the Settings page after the first start (they are printed on every bill).
INSERT INTO shop (id, name, address1, address2, address3, gstin) VALUES
 (1, 'YOUR SHOP NAME',
  'Building / door number',
  'Street, town, district',
  'STATE - PIN CODE', '');

INSERT INTO category (name) VALUES ('Shirts'), ('Kids Shirts');
INSERT INTO item (name, category_id, unit, gst_rate, sale_rate) VALUES ('SHIRT', 1, 'Pcs', 5, 38500);
