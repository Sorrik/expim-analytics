import unittest
from decimal import Decimal
from app import dashboard, pct
from ledger import connect, init_db, report, add_operation


class LedgerTest(unittest.TestCase):
    def setUp(self):
        self.db = connect(':memory:')
        init_db(self.db)
        self.addCleanup(self.db.close)

    def test_seed_financials_and_fifo_lots(self):
        data = report(self.db, '2026-12-01', '2026-12-07')
        total = data['total']
        self.assertEqual((total['revenue'], total['cogs'], total['expenses'], total['profit']),
                         (690000, 400000, 129000, 161000))
        self.assertEqual(total['margin'], Decimal(70) / 3)
        self.assertEqual(pct(total['margin']), '23,33%')
        self.assertEqual((total['commission'], total['logistics'], total['advertising']),
                         (69000, 27000, 33000))
        self.assertEqual([(a['quantity'],a['unit_cost']) for a in data['allocations'][1]],
                         [(1,80000),(1,100000)])
        self.assertEqual([(r['quantity'],r['value']) for r in data['stock']], [(1,100000),(3,180000)])
        self.assertEqual([r['profit'] for r in data['rows']], [65000,20000,76000])
        self.assertEqual({r['name']: r['profit'] for r in data['marketplaces']}, {'Ozon':141000,'WB':20000})

    def test_period_preserves_previous_fifo_and_historical_stock(self):
        data = report(self.db, '2026-12-06', '2026-12-06')
        self.assertEqual(data['total']['cogs'], 100000)
        self.assertEqual(data['total']['profit'], 20000)
        self.assertEqual([(r['quantity'],r['value']) for r in data['stock']], [(1,100000),(5,300000)])
        self.assertEqual([(r['receipt_id'], r['quantity'], r['value']) for r in data['stock_lots']],
                         [(2, 1, 100000), (3, 5, 300000)])
        self.assertEqual(len(data['receipts']), 0)
        empty = report(self.db, '2026-12-08', '2026-12-08')
        self.assertIsNone(empty['total']['margin'])
        self.assertEqual(sum(r['value'] for r in empty['stock']), 280000)

    def test_recalculation_backdated_receipt_and_atomic_oversell(self):
        add_operation(self.db, dict(kind='receipt',product='1',day='2026-11-30',quantity='1',price='500'))
        data = report(self.db,'2026-12-01','2026-12-07')
        self.assertEqual(data['rows'][0]['cogs'],130000)
        self.assertEqual(data['total']['profit'],211000)
        add_operation(self.db,dict(kind='sale',listing='2',day='2026-12-08',quantity='2',price='1500',commission='100'))
        data = report(self.db,'2026-11-30','2026-12-08')
        self.assertEqual(data['total']['profit'],301000)
        self.assertEqual(data['stock'][0]['quantity'],0)
        with self.assertRaisesRegex(ValueError,'Недостаточно товара'):
            add_operation(self.db,dict(kind='sale',listing='1',day='2026-12-02',quantity='2',price='1500'))
        # The backdated sale itself fits, but makes later sales impossible.
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM sales').fetchone()[0],4)
        self.assertEqual(report(self.db,'2026-11-30','2026-12-08')['total']['profit'],301000)
        with self.assertRaises(ValueError):
            add_operation(self.db,dict(kind='receipt',product='1',day='2026-12-09',quantity='1',price='-1'))

    def test_same_day_zero_revenue_and_rounding(self):
        day = '2026-11-30'
        sale = dict(kind='sale', listing='1', day=day, quantity='1', price='0.32')
        with self.assertRaisesRegex(ValueError, 'Недостаточно'):
            add_operation(self.db, sale)
        add_operation(self.db, dict(kind='receipt', product='1', day=day, quantity='2', price='0,31'))
        add_operation(self.db, sale)
        add_operation(self.db, dict(sale, listing='2', price='0', commission='0.01'))
        result = report(self.db, day, day)
        a, b = result['rows']
        self.assertEqual((a['profit'], pct(a['margin'])), (1, '3,13%'))
        self.assertEqual((b['profit'], b['margin']), (-32, None))
        self.assertEqual(result['total']['profit'], -31)
        self.assertEqual(result['stock'][0]['quantity'], 0)

    def test_bad_input_leaves_ledger_intact(self):
        sale = dict(kind='sale', listing='1', day='2026-12-08', quantity='1', price='1000')
        before = list(self.db.iterdump())
        for key, values in {
            'day': ['2026-02-29', '2026-W50-1', '20261201', ''],
            'quantity': ['0', '1.5', '1_0', '-1', '1000001'],
            'price': ['1_0', '-1', '1.111', 'NaN', '1e4', '100000000.01', ''],
            'listing': ['0', '999', '1.0'], 'commission': ['-1', ''], 'kind': ['refund']
        }.items():
            for value in values:
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    add_operation(self.db, {**sale, key: value})
        with self.assertRaises(ValueError):
            report(self.db, '2026-12-07', '2026-12-01')
        self.assertEqual(list(self.db.iterdump()), before)

    def test_group_by_product_identity(self):
        with self.db:
            self.db.execute("UPDATE products SET name='Одинаковое название'")
        result = report(self.db, '2026-12-01', '2026-12-07')
        self.assertEqual([(r['id'], r['profit']) for r in result['products']],
                         [(1, 85000), (2, 76000)])

    def test_sales_filter_stays_selected_when_group_has_no_sales(self):
        for group in ('product-1', 'marketplace-2'):
            with self.subTest(group=group):
                status, page = dashboard(self.db, dict(
                    start='2026-12-07', end='2026-12-07', view='sales', group=group))
                self.assertEqual(status, 200)
                self.assertIn('Нет продаж за выбранный период.', page)
                self.assertNotIn('<details>', page)
                self.assertIn(f'group={group}&amp;mode=profit" aria-current="page"', page)


if __name__ == '__main__':
    unittest.main()
