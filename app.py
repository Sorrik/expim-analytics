"""Local web prototype. Run: python app.py"""
import argparse
from contextlib import closing
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import secrets
import sqlite3
from urllib.parse import parse_qs, urlencode, urlsplit

from ledger import KINDS, connect, init_db, transaction, report, add_operation, valid_day, margin, totals

ROOT = Path(__file__).resolve().parent
DB_PATH = ROOT / 'expim.sqlite3'
CSRF = secrets.token_urlsafe(24)
FEES = dict(commission='Комиссия', logistics='Логистика', advertising='Реклама')


def h(value):
    return escape(str(value), quote=True)


def rub(cents):
    sign = '−' if cents < 0 else ''
    whole, fractional = divmod(abs(cents), 100)
    number = f'{sign}{whole:,}'.replace(',', '\u00a0')
    return number + (f',{fractional:02d}' if fractional else '') + '\u00a0₽'


def pct(value):
    if value is None:
        return '—'
    rounded = value.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
    return str(rounded if rounded else '0.00').replace('.', ',') + '%'


def short_day(day):
    return date.fromisoformat(day).strftime('%d.%m.%Y')


def tone(value):
    return 'positive' if value > 0 else 'negative' if value < 0 else ''


def table(headers, rows, empty='Нет операций за выбранный период.'):
    body = ''.join('<tr>' + ''.join(
        f'<td data-label="{h(label)}"><span>{cell}</span></td>'
        for label, cell in zip(headers, row, strict=True)) + '</tr>' for row in rows)
    if not body:
        body = f'<tr><td colspan="{len(headers)}" class="empty">{h(empty)}</td></tr>'
    head = ''.join(f'<th scope="col">{h(x)}</th>' for x in headers)
    layout = 'wide' if len(headers) > 3 and rows else ''
    return f'''<div class="table-scroll {layout}"><table><thead><tr>{head}</tr></thead>
        <tbody>{body}</tbody></table></div>'''


def market(name):
    css = 'ozon' if name == 'Ozon' else 'wb'
    return f'<span class="tag {css}">{h(name)}</span>'


VIEWS = {'overview': 'Сводка', 'sales': 'Продажи', 'receipts': 'Поступления', 'inventory': 'Остатки'}


def report_link(start, end, view, **filters):
    return '/?' + h(urlencode(dict(start=start, end=end, view=view, **filters)))


def summary_table(rows, key, start, end):
    first = 'Площадка' if key == 'marketplace' else 'Товар'
    body = []
    for r in sorted(rows, key=lambda x: -x['profit']):
        label = market(r['name']) if key == 'marketplace' else h(r['name'])
        url = report_link(start, end, 'sales', group=f'{key}-{r["id"]}')
        ratio = pct(margin(r['expenses'], r['revenue']))
        body.append([f'<a class="drill" href="{url}">{label} →</a>',
                     r['quantity'], rub(r['revenue']), rub(r['cogs']),
                     rub(r['expenses']), ratio,
                     f'<strong class="{tone(r["profit"])}">{rub(r["profit"])}</strong>',
                     pct(r['margin'])])
    return table([first, 'Продано, шт.', 'Выручка', 'FIFO', 'Расходы',
                  'Расходы / выручка', 'Прибыль', 'Маржа'], body)


def period(db, params):
    first, last = db.execute('''SELECT MIN(day), MAX(day) FROM (
        SELECT day FROM receipts UNION ALL SELECT day FROM sales
    )''').fetchone()
    today = date.today().isoformat()
    start = valid_day(params.get('start', first or today))
    end = valid_day(params.get('end', last or today))
    if start > end:
        raise ValueError('Начало периода не может быть позже окончания.')
    return start, end


def metrics(data, start, end):
    total = data['total']
    qty = sum(r['quantity'] for r in data['stock'])
    value = sum(r['value'] for r in data['stock'])
    cards = [
        ('Прибыль', total['profit'], 'Маржа ' + pct(total['margin']), 'sales',
         'M3 17l6-6 4 4 8-10m-7 0h7v7'),
        ('Выручка', total['revenue'], f'Продано {total["quantity"]} шт.', 'sales',
         'M3 4h3l3 12h10l3-9H7M10 20h.1M18 20h.1'),
        ('Себестоимость', total['cogs'], 'По методу FIFO', 'sales',
         'M3 7l9-5 9 5-9 5zM3 7v10l9 5 9-5V7m-9 5v10'),
        ('Расходы', total['expenses'], pct(margin(total['expenses'], total['revenue'])) + ' от выручки' if total['revenue'] else 'За период', 'fees',
         'M4 5h16v14H4zM4 10h16M8 15h3'),
        ('Остатки', value, f'{qty} шт. на {short_day(end)}', 'inventory',
         'M3 21V8l9-5 9 5v13H3m5 0V11h8v10m-8-5h8'),
    ]
    return ''.join(f'''<a href="{report_link(start, end, 'sales', mode='fees') if target == 'fees' else report_link(start, end, target)}" class="metric">
        <span>{label}<svg viewBox="0 0 24 24" aria-hidden="true"><path d="{icon}"/></svg></span>
        <strong class="{tone(amount) if i == 0 else ''}">{rub(amount)}</strong>
        <small>{note}</small></a>''' for i, (label, amount, note, target, icon) in enumerate(cards))


def product_chart(products, start, end):
    if not products:
        return '<p class="empty">Нет продаж за период.</p>'
    maximum = max(1, *(abs(row['profit']) for row in products))
    bars = []
    for row in sorted(products, key=lambda x: -x['profit']):
        profit = row['profit']
        width = 100 * abs(profit) / maximum
        url = report_link(start, end, 'sales', group=f'product-{row["id"]}')
        bars.append(f'''<a href="{url}" class="bar-row">
            <div class="line"><b>{h(row["name"])}</b>
            <span>Маржа {pct(row["margin"])}</span>
            <strong class="{tone(profit)}">{rub(profit)}</strong></div>
            <div class="track"><div class="{tone(profit)}" style="width:{width:.4f}%"></div></div>
            </a>''')
    return ''.join(bars)


def expense_chart(total):
    amount = total['expenses']
    if not amount:
        return '<p class="empty">За период расходов нет.</p>'
    legend = []
    stops = []
    running = 0
    for key in KINDS:
        share = total[key] * 100 / amount
        color = f'var(--{key})'
        stops.append(f'{color} {running:.5f}% {running + share:.5f}%')
        running += share
        label = f'{share:.1f}%'.replace('.', ',')
        legend.append(f'''<div class="line"><i style="background:{color}"></i>
            {FEES[key]}<span>{label}</span><b>{rub(total[key])}</b></div>''')
    return f'''<div class="expenses">
        <div class="ring" aria-hidden="true" style="background:conic-gradient({','.join(stops)})">
        <b>{rub(amount)}</b></div><div class="legend">{''.join(legend)}</div></div>'''


def overview(data, start, end):
    sales = report_link(start, end, 'sales')
    return f'''
    <section class="metrics" aria-label="Ключевые показатели">{metrics(data, start, end)}</section>
    <section class="charts">
        <article class="panel"><div class="line"><h2>Прибыль по товарам</h2>
            <a href="{sales}">Все продажи →</a></div>
            {product_chart(data['products'], start, end)}</article>
        <article class="panel"><div class="line"><h2>Структура расходов</h2>
            <a href="{sales}&amp;mode=fees">По продажам →</a></div>
            {expense_chart(data['total'])}</article>
    </section>
    <section class="panel">
        <div class="line section-title"><h2>Сравнение за период</h2>
            <div class="switch" role="group" aria-label="Сравнить">
                <button type="button" aria-pressed="true" aria-controls="markets">Площадки</button>
                <button type="button" aria-pressed="false" aria-controls="products">Товары</button>
            </div></div>
        <div id="markets">{summary_table(data['marketplaces'], 'marketplace', start, end)}</div>
        <div id="products" hidden>{summary_table(data['products'], 'product', start, end)}</div>
    </section>'''


def inventory(data, end):
    qty = sum(r['quantity'] for r in data['stock'])
    value = sum(r['value'] for r in data['stock'])
    stock = table(['Товар', 'В наличии, шт.', 'Стоимость'], [
        [h(r['product']), r['quantity'], rub(r['value'])] for r in data['stock']])
    lots = table(['Товар', 'Партия', 'Поступление', 'Остаток, шт.', 'Цена за шт.', 'Стоимость'], [
        [h(r['product']), f'№{r["receipt_id"]}', short_day(r['day']), r['quantity'],
         rub(r['unit_cost']), rub(r['value'])] for r in data['stock_lots']], 'Нет остатков на эту дату.')
    return f'''<section class="panel"><h2>{rub(value)} в товаре · {qty} шт.</h2>
        <p>Общий склад на конец дня {short_day(end)}. Учтены все операции с начала истории.</p>
        {stock}</section>
        <section class="panel"><h2>Остатки по партиям</h2>{lots}</section>'''


def receipts_view(receipts):
    amount = sum(r['unit_cost'] * r['quantity'] for r in receipts)
    qty = sum(r['quantity'] for r in receipts)
    rows = table(['Дата', 'Партия', 'Товар', 'Количество, шт.', 'Цена за шт.', 'Сумма'], [
        [short_day(r['day']), f'№{r["id"]}', h(r['product']), r['quantity'],
         rub(r['unit_cost']), rub(r['quantity'] * r['unit_cost'])] for r in reversed(receipts)])
    return f'<section class="panel"><h2>Поступило {qty} шт. на {rub(amount)}</h2>{rows}</section>'


def sales_view(data, start, end, params, products, marketplaces):
    groups = {'all': ('Все продажи', data['rows'])}
    # Keep a selected product or marketplace even when it has no sales this period.
    for key, catalog in [('product', products), ('marketplace', marketplaces)]:
        for item_id, name in catalog:
            group = f'{key}-{item_id}'
            groups[group] = (name, [r for r in data['rows'] if r[key + '_id'] == item_id])
    selected = params.get('group', 'all')
    if selected not in groups:
        selected = 'all'
    rows = groups[selected][1]
    total = totals(rows)
    mode = 'fees' if params.get('mode') == 'fees' else 'profit'
    tabs = ''.join(
        f'<a href="{report_link(start, end, "sales", group=selected, mode=key)}" '
        f'aria-current="{"page" if mode == key else "false"}">{label}</a>'
        for key, label in [('profit', 'Прибыль'), ('fees', 'Расходы')])
    selectors = ''.join(
        f'<a href="{report_link(start, end, "sales", group=key, mode=mode)}" '
        f'aria-current="{"page" if selected == key else "false"}">{h(name)}</a>'
        for key, (name, _) in groups.items())
    if mode == 'fees':
        breakdown = ' + '.join(f'{FEES[k].lower()} {rub(total[k])}' for k in KINDS)
        formula = f'Расходы {rub(total["expenses"])} = {breakdown}'
    else:
        formula = (f'Выручка {rub(total["revenue"])} − FIFO {rub(total["cogs"])} '
                   f'− расходы {rub(total["expenses"])} = прибыль {rub(total["profit"])}')
    if not rows:
        return f'''<section class="panel"><div class="line section-title">
          <div class="groups">{selectors}</div><div class="switch">{tabs}</div></div>
          <p class="empty">Нет продаж за выбранный период.</p></section>'''
    return f'''<section class="panel"><div class="line section-title">
        <div class="groups">{selectors}</div><div class="switch">{tabs}</div></div>
        <div class="formula">{formula}</div>
        <p>Раскройте продажу, чтобы увидеть исходные партии, расходы и расчёт прибыли.</p>
        {fifo_details(rows, data['allocations'], mode)}</section>'''


def fifo_details(rows, allocations, mode):
    details = []
    for r in reversed(rows):
        lots = table(['Партия','Поступление','Списано, шт.','Цена / шт.','Себестоимость'], [
            [f'№{a["receipt_id"]}', short_day(a['day']), a['quantity'], rub(a['unit_cost']),
             rub(a['quantity'] * a['unit_cost'])] for a in allocations[r['id']]])
        if mode == 'fees':
            breakdown = ' · '.join(f'{FEES[k]} {rub(r[k])}' for k in KINDS)
            result = f'Расходы {rub(r["expenses"])}'
        else:
            breakdown = f'Выручка {rub(r["revenue"])} · FIFO {rub(r["cogs"])} · Расходы {rub(r["expenses"])}'
            result = f'<b class="{tone(r["profit"])}">Прибыль {rub(r["profit"])}</b>'
        details.append(f'''<details><summary>
          <span>{market(r['marketplace'])} {h(r['product'])} · {r['quantity']} шт.
          <small>{short_day(r['day'])} · №{r['id']}</small></span>
          <small>{breakdown}</small><strong>{result}</strong></summary>
          <div class="detail-content">{lots}
          <p>Выручка {rub(r['revenue'])} ({r['quantity']} × {rub(r['unit_price'])}).
          Комиссия {rub(r['commission'])}, логистика {rub(r['logistics'])}, реклама {rub(r['advertising'])}.</p>
          <p class="formula">Прибыль = {rub(r['revenue'])} − {rub(r['cogs'])} − {rub(r['expenses'])}
          = <strong>{rub(r['profit'])}</strong>. Маржа {pct(r['margin'])}.</p></div></details>''')
    return ''.join(details) or '<p class="empty">Нет продаж за период.</p>'


def operation_form(kind, options, start, end, failed, message, context):
    sale = kind == 'sale'
    form = failed if failed and failed.get('kind') == kind else {}
    field = 'listing' if sale else 'product'
    title = 'Продажа' if sale else 'Поступление'
    button = 'Сохранить продажу' if sale else 'Сохранить поступление'
    choices = ''.join(
        f'<option value="{i}" {"selected" if form.get(field) == str(i) else ""}>{h(label)}</option>'
        for i, label in options)

    def amount(name, label, default=''):
        return f'''<label>{label}<input name="{name}" type="text" inputmode="decimal"
            pattern="[0-9]{{1,9}}([.,][0-9]{{1,2}})?" maxlength="12" required
            title="Введите сумму в рублях, до двух знаков после запятой"
            value="{h(form.get(name, default))}" placeholder="0,00"></label>'''

    fees = ''
    if sale:
        fields = ''.join(amount(k, f'{label}, ₽', '0') for k, label in FEES.items())
        fees = f'<fieldset><legend>Расходы за всю продажу</legend><div class="fee-inputs">{fields}</div></fieldset>'
    error = f'<div role="alert" class="notice">{h(message)}</div>' if form else ''
    return f'''<form id="{kind}" method="post" action="/operations" aria-label="{title}">
        {context}
        {error}
        <input type="hidden" name="csrf" value="{CSRF}">
        <input type="hidden" name="start" value="{start}"><input type="hidden" name="end" value="{end}">
        <input type="hidden" name="kind" value="{kind}">
        <div class="form-grid">
        <label>Дата<input type="date" name="day" required value="{h(form.get('day', end))}"></label>
        <label>{'Товар и площадка' if sale else 'Товар'}<select name="{field}">{choices}</select></label>
        <label>Количество, шт.<input name="quantity" type="number" min="1" max="1000000"
            required value="{h(form.get('quantity', ''))}" placeholder="1"></label>
        {amount('price', 'Цена продажи за шт., ₽' if sale else 'Цена закупки за шт., ₽')}
        </div>{fees}
        <p class="date-note" hidden>Период отчёта расширится до даты операции.</p>
        <div class="actions"><button type="button" class="button" data-close>Отмена</button>
        <button class="primary">{button}</button></div></form>'''



def dashboard(db, params, message='', failed=None):
    with transaction(db):
        try:
            start, end = period(db, params)
        except ValueError as exc:
            start, end = period(db, {})
            message = f'{exc} Показана вся история.'
            failed = {}
        data = report(db, start, end)
        products = db.execute('SELECT id,name FROM products ORDER BY name').fetchall()
        marketplaces = db.execute('SELECT id,name FROM marketplaces ORDER BY name').fetchall()
        listings = db.execute('''SELECT l.id,p.name || ' · ' || m.name FROM listings l
            JOIN products p ON p.id=l.product_id JOIN marketplaces m ON m.id=l.marketplace_id
            ORDER BY p.name,m.name''').fetchall()
    error = failed is not None
    view = params.get('view', 'overview')
    if view not in VIEWS:
        view = 'overview'
    if view == 'sales':
        content = sales_view(data, start, end, params, products, marketplaces)
    elif view == 'inventory':
        content = inventory(data, end)
    elif view == 'receipts':
        content = receipts_view(data['receipts'])
    else:
        content = overview(data, start, end)
    title = 'Финансовая сводка' if view == 'overview' else VIEWS[view]
    links = ''.join(f'<a href="{report_link(start, end, key)}" '
                    f'aria-current="{"page" if key == view else "false"}">{label}</a>'
                    for key, label in VIEWS.items())
    banner = ''
    if message and not failed:
        banner = f'<div role="{"alert" if error else "status"}" class="notice">{h(message)}</div>'
    initial = 'sale' if (failed or {}).get('kind') == 'sale' or (not failed and view == 'sales') else 'receipt'
    filters = ''.join(f'<input type="hidden" name="{key}" value="{h(params[key])}">'
                      for key in ('mode', 'group') if key in params and view == 'sales')
    context = f'<input type="hidden" name="view" value="{view}">{filters}'
    html = f'''<!doctype html>
<html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>EXPIM | Управленческая аналитика</title>
<link rel="stylesheet" href="/style.css"><script defer src="/dashboard.js"></script></head>
<body id="overview">
<header><div class="wrap top">
    <a class="brand" href="{report_link(start, end, 'overview')}"><svg viewBox="0 0 32 32" aria-hidden="true">
        <path d="M7 3H31L27 10H3ZM7 13H25L21 20H3ZM7 23H31L27 30H3Z"/></svg>EXPIM</a>
    <nav aria-label="Разделы отчёта">{links}</nav>
    <button class="primary" id="create" aria-haspopup="dialog">
        <span aria-hidden="true">＋</span>Добавить операцию</button>
</div></header>
<main class="wrap">
    <div class="heading"><div><h1>{title}</h1>
        <p>Ozon и Wildberries · {short_day(start)} – {short_day(end)}</p></div>
        <form class="filter" method="get" action="/">
            {context}
            <label>Начало периода<input name="start" type="date" required value="{start}"></label>
            <label>Конец периода<input name="end" type="date" required value="{end}"></label>
            <button>Применить</button><a class="button" href="/?view={view}">Вся история</a>
        </form></div>
    {banner}
    {content}
    <footer>EXPIM · Прибыль указана без налогов и общехозяйственных расходов.
        <a href="#overview">Наверх ↑</a></footer>
</main>
<dialog id="operation" aria-labelledby="dialog-title" data-initial="{initial}">
    <div class="line"><h2 id="dialog-title">Новая операция</h2>
        <button class="close" type="button" data-close aria-label="Закрыть">×</button></div>
    <div class="switch" role="group" aria-label="Вид операции">
        <button type="button" aria-controls="receipt">Поступление</button>
        <button type="button" aria-controls="sale">Продажа</button>
    </div>
    {operation_form('receipt', products, start, end, failed, message, context)}
    {operation_form('sale', listings, start, end, failed, message, context)}
</dialog>
</body></html>'''
    return (400 if error else 200), html


class Handler(BaseHTTPRequestHandler):
    def respond(self, status, content, mime='text/html; charset=utf-8'):
        body = content.encode('utf-8') if isinstance(content, str) else content
        self.send_response(status)
        self.send_header('Content-Type', mime)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('Content-Security-Policy', "default-src 'none'; script-src 'self'; "
                         "style-src 'self' 'unsafe-inline'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        url = urlsplit(self.path)
        if url.path in ('/style.css', '/dashboard.js'):
            mime = 'text/css' if url.path.endswith('.css') else 'text/javascript'
            return self.respond(200, (ROOT / 'static' / url.path[1:]).read_bytes(), mime + '; charset=utf-8')
        if url.path != '/':
            return self.respond(404, 'Не найдено', 'text/plain; charset=utf-8')
        params = {k: v[0] for k, v in parse_qs(url.query, keep_blank_values=True).items()}
        message = 'Операция сохранена. Отчёт пересчитан.' if params.get('saved') == '1' else ''
        with closing(connect(DB_PATH)) as db:
            self.respond(*dashboard(db, params, message))

    def do_POST(self):
        if urlsplit(self.path).path != '/operations':
            return self.respond(404, 'Не найдено', 'text/plain; charset=utf-8')
        try:
            size = int(self.headers.get('Content-Length', '0'))
            if not 0 < size <= 16384:
                raise ValueError
            fields = parse_qs(self.rfile.read(size).decode('utf-8'), keep_blank_values=True,
                              max_num_fields=20, errors='strict')
            if any(len(values) != 1 for values in fields.values()):
                raise ValueError
            form = {k: v[0] for k, v in fields.items()}
        except ValueError:
            return self.respond(400, 'Некорректный запрос', 'text/plain; charset=utf-8')
        token = form.get('csrf', '')
        if not token.isascii() or not secrets.compare_digest(token, CSRF):
            return self.respond(403, 'Обновите страницу и повторите операцию.', 'text/plain; charset=utf-8')
        with closing(connect(DB_PATH)) as db:
            try:
                start, end = period(db, form)
                add_operation(db, form)
            except ValueError as exc:
                return self.respond(*dashboard(db, form, str(exc), form))
            except sqlite3.IntegrityError:
                return self.respond(*dashboard(db, form, 'Проверьте данные операции.', form))
            day = form['day']
            query = urlencode({'start': min(start, day), 'end': max(end, day), 'saved': '1'})
            self.send_response(303)
            self.send_header('Location', '/?' + query)
            self.end_headers()


def main():
    global DB_PATH
    parser = argparse.ArgumentParser(description='EXPIM local analytics prototype')
    parser.add_argument('--port', type=int, default=8000)
    parser.add_argument('--db', type=Path, default=DB_PATH)
    args = parser.parse_args()
    DB_PATH = args.db.resolve()
    with closing(connect(DB_PATH)) as db:
        init_db(db)
    with ThreadingHTTPServer(('127.0.0.1', args.port), Handler) as server:
        print(f'EXPIM: http://127.0.0.1:{server.server_port} | DB: {DB_PATH}', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    main()
