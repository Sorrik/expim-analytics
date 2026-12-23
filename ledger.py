"""Inventory and management reporting. Money is stored in integer kopecks."""
from collections import defaultdict, deque
from contextlib import contextmanager
from datetime import date
from decimal import Decimal
from pathlib import Path
import re
import sqlite3

ROOT = Path(__file__).resolve().parent
KINDS = ('commission', 'logistics', 'advertising')
FIELDS = ('quantity', 'revenue', 'cogs', *KINDS, 'expenses', 'profit')


def connect(path):
    db = sqlite3.connect(path, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys = ON')
    return db


@contextmanager
def transaction(db, write=False):
    db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
    try:
        yield
        db.commit()
    except BaseException:
        db.rollback()
        raise


def init_db(db):
    db.executescript((ROOT / 'schema.sql').read_text(encoding='utf-8'))
    with transaction(db, write=True):
        if db.execute('SELECT 1 FROM products LIMIT 1').fetchone():
            return
        db.executemany('INSERT INTO products VALUES (?,?,?)', [(1, 'A', 'Товар А'), (2, 'B', 'Товар Б')])
        db.executemany('INSERT INTO marketplaces VALUES (?,?)', [(1, 'Ozon'), (2, 'WB')])
        db.executemany('INSERT INTO listings VALUES (?,?,?,?)', [
            (1, 1, 1, 'OZ-A'), (2, 2, 1, 'WB-A'), (3, 1, 2, 'OZ-B'), (4, 2, 2, 'WB-B')])
        db.executemany('INSERT INTO receipts(product_id,day,quantity,unit_cost) VALUES (?,?,?,?)', [
            (1, '2026-12-01', 1, 80000),
            (1, '2026-12-03', 3, 100000),
            (2, '2026-12-04', 5, 60000)])
        for listing, day, qty, price, fees in [
            (1, '2026-12-05', 2, 150000, (30000, 10000, 15000)),
            (2, '2026-12-06', 1, 150000, (15000, 5000, 10000)),
            (3, '2026-12-07', 2, 120000, (24000, 12000, 8000))]:
            insert_sale(db, listing, day, qty, price, fees)
        rebuild_fifo(db)


def valid_day(value):
    try:
        if not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', value):
            raise ValueError
        return date.fromisoformat(value).isoformat()
    except (ValueError, TypeError):
        raise ValueError('Укажите корректную дату.') from None


def positive_int(value):
    if not re.fullmatch(r'[0-9]{1,7}', str(value)) or not 1 <= int(value) <= 1_000_000:
        raise ValueError('Количество должно быть целым числом от 1 до 1 000 000.')
    return int(value)


def money(value):
    if isinstance(value, str) and re.fullmatch(r'[0-9]{1,9}([.,][0-9]{1,2})?', value):
        cents = int(Decimal(value.replace(',', '.')) * 100)
        if cents <= 10_000_000_000:
            return cents
    raise ValueError('Укажите от 0 до 100 000 000 ₽, до двух знаков после запятой.')


def insert_sale(db, listing, day, qty, price, fees):
    sale_id = db.execute('INSERT INTO sales(listing_id,day,quantity,unit_price) VALUES (?,?,?,?)',
                         (listing, day, qty, price)).lastrowid
    db.executemany('INSERT INTO expenses(sale_id,kind,amount) VALUES (?,?,?)',
                   [(sale_id, kind, amount) for kind, amount in zip(KINDS, fees)])
    return sale_id


def rebuild_fifo(db):
    """Replay chronologically, receipts before sales on same day, then id.
    Caller owns a write transaction. No future stock or negative inventory.
    """
    events = db.execute('''
        SELECT id, product_id, day, quantity, 0 AS kind FROM receipts
        UNION ALL
        SELECT s.id, l.product_id, s.day, s.quantity, 1 FROM sales s
        JOIN listings l ON l.id=s.listing_id
        ORDER BY day, kind, id
    ''')
    lots = defaultdict(deque)
    allocations = []
    for event in events:
        queue = lots[event['product_id']]
        if event['kind'] == 0:
            queue.append([event['id'], event['quantity']])
            continue
        needed = event['quantity']
        while needed and queue:
            lot = queue[0]
            used = min(needed, lot[1])
            allocations.append((event['id'], lot[0], used))
            needed -= used
            lot[1] -= used
            if lot[1] == 0:
                queue.popleft()
        if needed:
            day = date.fromisoformat(event['day']).strftime('%d.%m.%Y')
            raise ValueError(f"Недостаточно товара на {day} для продажи №{event['id']} "
                             f"(не хватает {needed} шт.). Операция не сохранена.")
    db.execute('DELETE FROM fifo_allocations')
    db.executemany('INSERT INTO fifo_allocations VALUES (?,?,?)', allocations)


def add_operation(db, form):
    day = valid_day(form.get('day', ''))
    qty = positive_int(form.get('quantity', ''))
    price = money(form.get('price', ''))
    with transaction(db, write=True):
        if form.get('kind') == 'receipt':
            product = db.execute('SELECT id FROM products WHERE id=?', (form.get('product'),)).fetchone()
            if not product or str(product['id']) != str(form['product']):
                raise ValueError('Выберите товар.')
            db.execute('INSERT INTO receipts(product_id,day,quantity,unit_cost) VALUES (?,?,?,?)',
                       (product['id'], day, qty, price))
        elif form.get('kind') == 'sale':
            listing = db.execute('SELECT id FROM listings WHERE id=?', (form.get('listing'),)).fetchone()
            if not listing or str(listing['id']) != str(form['listing']):
                raise ValueError('Выберите товар и площадку.')
            fees = [money(form.get(k, '0')) for k in KINDS]
            insert_sale(db, listing['id'], day, qty, price, fees)
        else:
            raise ValueError('Неизвестный тип операции.')
        rebuild_fifo(db)


def margin(profit, revenue):
    return Decimal(100 * profit) / revenue if revenue else None


def totals(rows):
    out = {k: sum(row[k] for row in rows) for k in FIELDS}
    out['margin'] = margin(out['profit'], out['revenue'])
    return out


def grouped(rows, key):
    buckets = defaultdict(list)
    for row in rows:
        buckets[(row[key], row[key + '_id'])].append(row)
    return [dict(name=name, id=key_id, **totals(items))
            for (name, key_id), items in sorted(buckets.items())]


def report(db, start, end):
    start, end = valid_day(start), valid_day(end)
    if start > end:
        raise ValueError('Начало периода не может быть позже окончания.')
    query = (ROOT / 'report.sql').read_text(encoding='utf-8')
    rows = [dict(r) for r in db.execute(query, {'start': start, 'end': end})]
    for row in rows:
        row['expenses'] = sum(row[k] for k in KINDS)
        row['profit'] = row['revenue'] - row['cogs'] - row['expenses']
        row['margin'] = margin(row['profit'], row['revenue'])
    # Only allocations of sales up to the report end reduce historical stock.
    # Sum lot values in Python: the total can exceed SQLite's 64-bit SUM limit.
    stock = {}
    stock_lots = []
    for lot in db.execute('''
        WITH used AS (
            SELECT a.receipt_id, SUM(a.quantity) AS qty FROM fifo_allocations a
            JOIN sales s ON s.id=a.sale_id WHERE s.day<=? GROUP BY a.receipt_id
        ), remaining AS (
            SELECT r.id, r.day, r.product_id, r.quantity-COALESCE(u.qty,0) AS qty, r.unit_cost
            FROM receipts r LEFT JOIN used u ON u.receipt_id=r.id WHERE r.day<=?
        )
        SELECT p.id, p.name AS product, r.id AS receipt_id, r.day, r.unit_cost,
               COALESCE(r.qty,0) AS quantity,
               COALESCE(r.qty*r.unit_cost,0) AS value
        FROM products p LEFT JOIN remaining r ON r.product_id=p.id
        ORDER BY p.name,p.id,r.day,r.id
    ''', (end, end)):
        item = stock.setdefault(lot['id'], dict(product=lot['product'], quantity=0, value=0))
        item['quantity'] += lot['quantity']
        item['value'] += lot['value']
        if lot['quantity']:
            stock_lots.append(dict(lot))
    receipts = [dict(r) for r in db.execute('''
        SELECT r.*, p.name AS product FROM receipts r
        JOIN products p ON p.id=r.product_id WHERE r.day BETWEEN ? AND ? ORDER BY r.day,r.id
    ''', (start, end))]
    allocations = defaultdict(list)
    for a in db.execute('''
        SELECT a.sale_id, r.id AS receipt_id, r.day, a.quantity, r.unit_cost
        FROM fifo_allocations a JOIN receipts r ON r.id=a.receipt_id
        JOIN sales s ON s.id=a.sale_id WHERE s.day BETWEEN ? AND ?
        ORDER BY r.day,r.id
    ''', (start, end)):
        allocations[a['sale_id']].append(dict(a))
    return dict(rows=rows, total=totals(rows), products=grouped(rows, 'product'),
                marketplaces=grouped(rows, 'marketplace'), stock=list(stock.values()),
                receipts=receipts, allocations=allocations, stock_lots=stock_lots)
