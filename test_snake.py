import io, json, os, tempfile, unittest
from unittest.mock import patch
from pathlib import Path
import importlib.util
from concurrent.futures import ThreadPoolExecutor

class SnakeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        spec = importlib.util.spec_from_file_location('test_site', Path(__file__).with_name('server.py'))
        self.site = importlib.util.module_from_spec(spec)
        with patch.dict(os.environ, DB_PATH=str(Path(tmp.name)/'test.sqlite')):
            spec.loader.exec_module(self.site)
        self.player = dict(firstName='Тест', lastName='Игрок')
        self.clock = 1000000
        clock = patch.object(self.site.time, 'time', lambda: self.clock)
        clock.start()
        self.addCleanup(clock.stop)

    def post(self, endpoint, payload, expected=200):
        body = json.dumps(payload).encode()
        env = dict(PATH_INFO='/api/snake/'+endpoint, REQUEST_METHOD='POST',
                   CONTENT_TYPE='application/json', CONTENT_LENGTH=str(len(body)))
        env['wsgi.input'] = io.BytesIO(body)
        status = []
        response = self.site.application(env, lambda code, headers: status.append(int(code[:3])))
        self.assertEqual(status, [expected])
        return json.loads(b''.join(response))

    def start(self):
        with patch.object(self.site.secrets, 'randbelow', return_value=142):
            data = self.post('start', self.player)
        self.assertNotIn('seed', data)
        self.assertEqual(len(data['food']), 6)
        return dict(self.player, runId=data['runId'], moves='0000', score=1, endedEarly=True)

    def test_validation(self):
        self.post('start', dict(self.player, seed=1), 400)
        game = self.start()
        self.post('scores', game, 400)
        self.clock += 5
        for change in (dict(seed=42), dict(score=179), dict(firstName='Другой'),
                       dict(runId='x'*43), dict(moves='0002'), dict(endedEarly=False),
                       dict(endedEarly=1), dict(score=True), dict(food=[])):
            self.post('scores', dict(game, **change), 400)
        self.post('scores', dict(self.player, seed=1, score=1, moves='0000'), 400)
        self.post('scores', game)
        self.post('scores', dict(game, moves='00000', score=2), 400)
        with self.site.db() as c:
            c.execute('DELETE FROM snake_scores')
        self.post('scores', game)
        with self.site.db() as c:
            self.assertEqual(c.execute('SELECT count(*) FROM snake_scores').fetchone()[0], 0)

    def test_progress(self):
        game = self.start()
        cp = dict(game, moves='0000000', score=4)
        self.post('food', cp, 400)
        self.clock += 10
        self.post('food', game, 400)
        result = self.post('food', cp)
        self.assertEqual(len(result['food']), 10)
        self.assertEqual(self.post('food', cp), result)
        self.post('scores', game, 400)
        self.post('scores', dict(cp, moves='000000000', score=5, endedEarly=False))

    def test_concurrent(self):
        high = dict(self.start(), moves='0000000', score=4)
        low = dict(self.start(), firstName='  ТЕСТ ')
        self.clock += 10
        with ThreadPoolExecutor(2) as pool:
            list(pool.map(lambda g:self.post('scores',g), [low, high]))
        with self.site.db() as c:
            self.assertEqual([r[0] for r in c.execute('SELECT score FROM snake_scores')], [4])

    def test_expiry_and_limit(self):
        game = self.start()
        for _ in range(19):
            self.start()
        self.post('start', self.player, 429)
        self.clock += 86401
        self.post('scores', game, 400)
        self.start()


    def test_paid_attempts(self):
        self.site.CUP_ENABLED = self.site.CUP_DEMO = True
        key = 'a'*64
        order = dict(self.player,key=key,method='demo',join=True,qty=2,order='a'*32)
        for _ in range(2):
            state = self.post('cup', order)
            self.assertEqual((state['attempts'],state['total']),(2,3000))
        # An outdated client must not spend an attempt.
        self.post('start', dict(self.player, cupKey=key, spent=0), 400)
        self.assertEqual(self.post('cup', dict(key=key))['attempts'], 2)
        def start(_):
            try:
                return self.site.start_snake(dict(self.player,cupKey=key,audit=self.site.SNAKE_AUDIT_VERSION,spent=0))['attempts']
            except ValueError:
                return None
        with ThreadPoolExecutor(2) as pool:
            self.assertCountEqual(pool.map(start,range(2)),[1,None])
        self.assertEqual(self.post('start',dict(self.player,cupKey=key,audit=self.site.SNAKE_AUDIT_VERSION,spent=1))['attempts'],0)
        self.post('start',dict(self.player,cupKey=key,audit=self.site.SNAKE_AUDIT_VERSION,spent=2),400)
        self.clock += 86401
        self.start()
        self.assertEqual(self.post('cup',dict(key=key))['attempts'],0)
        self.assertEqual(self.post('cup',dict(order,order='b'*32,qty=1))['attempts'],1)

    def test_hidden_standings_and_final(self):
        site = self.site
        site.CUP_ENABLED = site.CUP_DEMO = True
        site.CUP_END = self.clock + 1000
        for char, name in [('a','Первый'),('b','Второй')]:
            key = char*64
            player = dict(self.player,firstName=name)
            self.post('cup',dict(player,key=key,method='demo',join=True,qty=1,order=char*32))
            run = self.post('start',dict(player,cupKey=key,audit=self.site.SNAKE_AUDIT_VERSION,spent=0))
            self.clock += 2
            self.post('scores',dict(player,runId=run['runId'],moves='0000',score=1,endedEarly=True))
        before = self.post('cup',dict(key='b'*64))
        self.assertEqual(before['scores'],[])
        self.assertNotIn('Первый',str(before))
        self.assertEqual((before['personalBest'],before['count'],before['total']),(1,2,3000))
        anon = self.post('cup',dict(key='c'*64))
        self.assertIsNone(anon['personalBest'])
        self.assertNotIn('firstName',anon)
        self.clock=site.CUP_END-1
        self.assertFalse(self.post('cup',dict(key='b'*64))['sales'])
        self.clock=site.CUP_END
        final=self.post('cup',dict(key='b'*64))
        self.assertTrue(final['closed'])
        self.assertEqual([r['firstName'] for r in final['scores']],['Первый','Второй'])
        self.assertTrue(final['scores'][1]['mine'])
        self.assertEqual(final['remainingMs'],0)

    def test_admin_cup(self):
        site = self.site
        site.ADMIN = 'test'
        site.CUP_ENABLED = site.CARD_ENABLED = True

        def page(auth=True):
            headers = {'Authorization': 'Basic YWRtaW46dGVzdA=='} if auth else {}
            status, _, body = site.SiteRequest('/admin', headers, io.BytesIO()).dispatch('GET')
            self.assertEqual(status, 200 if auth else 401)
            return body.decode()

        self.assertIn('Пока нет платежей', page())
        key = 'b'*64
        for char, qty in [('a', 2), ('b', 3), ('c', 5)]:
            data = dict(self.player,key=key,method='card',join=True,qty=qty,order=char*32)
            label = self.post('cup', data)['label']
            if char == 'c':
                continue
            with site.db() as c:
                for _ in range(2):
                    site.credit(c, 'operation-'+char, label, site.checkout_total(qty,'card'), qty*1500, 'card')
        for spent in range(2):
            self.post('start', dict(self.player,cupKey=key,audit=self.site.SNAKE_AUDIT_VERSION,spent=spent))
        with site.db() as c:
            c.execute('UPDATE cup_entries SET score=8, achieved=?', (self.clock,))
            site.credit(c, '<unknown>', 'missing', 1000, 970, 'card')
            c.execute("INSERT INTO cup_payments VALUES('legacy','old',500,480,0)")
        site.CUP_ENABLED = False
        self.assertNotIn('operation-a', page(False))
        result = page()
        self.assertIn('История платежей · 4', result)
        self.assertEqual(result.count('operation-a'),1)
        self.assertIn('Проверить возврат · 2', result)
        self.assertIn('Заказ не найден', result)
        self.assertIn('Нет даты', result)
        self.assertIn('&lt;unknown&gt;', result)
        self.assertNotIn('<unknown>', result)
        self.assertNotIn(key, result)
        player_row = next(row for row in result.split('</tr>') if '/admin/player/1"' in row and 'Тест Игрок' in row and '<td>8</td>' in row)
        self.assertRegex(player_row, r'<td>8</td>\s*<td>5</td><td>\+0</td><td>2</td><td>3</td>')
        for title, total in [('Оплачено','92,33'), ('Получено','89,50'), ('Комиссии','2,83'),
                             ('Призовой фонд','75,00'), ('На проверке','14,50')]:
            self.assertIn(f'<dt>{title}</dt><dd>{total} ₽</dd>', result)

    def test_card_fee(self):
        site = self.site
        site.CUP_ENABLED = site.CARD_ENABLED = True
        key = 'd'*64
        for qty in range(1,101):
            gross = site.checkout_total(qty,'card')
            self.assertLess((gross-1)*97,qty*1500*100)
            self.assertGreaterEqual(gross*97,qty*1500*100)
        order = dict(self.player,key=key,method='card',join=True,qty=3,order='e'*32)
        state = self.post('cup',order)
        self.assertEqual(state['amount'],'46.40')
        with site.db() as c:
            site.credit(c,'short',state['label'],4500,4365,'card')
            site.credit(c,'low',state['label'],4640,4499,'card')
        self.assertEqual(self.post('cup',dict(key=key))['attempts'],0)
        with site.db() as c:
            site.credit(c,'paid',state['label'],4640,4501,'card')
            site.credit(c,'paid',state['label'],4640,4501,'card')
        state = self.post('cup',dict(key=key))
        self.assertEqual((state['attempts'],state['total']),(3,4501))

    def test_sbp(self):
        self.site.CUP_ENABLED = self.site.SBP_ENABLED = True
        key = 'b'*64
        pid = '1234567890-abcd'
        payment = dict(id=pid,confirmation={'confirmation_url':'https://example.org/'},
                       status='pending',paid=True,test=False,payment_method={'type':'sbp'},
                       amount=dict(currency='RUB',value='30.00'),income_amount=dict(currency='RUB',value='29.80'))
        with patch.object(self.site,'kassa',return_value=payment) as api:
            order = dict(self.player,key=key,method='sbp',join=True,qty=2,order='c'*32)
            self.assertEqual(self.post('cup',order)['attempts'],0)
            payload = api.call_args.args[1]
            self.assertEqual(payload['amount']['value'],'30.00')
            payment['metadata'] = payload['metadata']
            self.site.confirm_sbp(pid)
            self.assertEqual(self.post('cup',dict(key=key))['attempts'],0)
            payment['status']='succeeded'
            for _ in range(2):
                self.site.confirm_sbp(pid)
            state=self.post('cup',dict(key=key))
            self.assertEqual((state['attempts'],state['total']),(2,2980))

if __name__ == '__main__':
    unittest.main()
