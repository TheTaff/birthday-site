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
        with self.site.db() as c:
            row, risk = next(self.site.scan_replays(c, self.clock))
        self.assertEqual(len(risk['timing']),2)
        first, last = risk['timing']
        self.assertEqual((first['end'], first['observed'], first['kind']), (7,10000,'delay'))
        self.assertEqual((last['start'],last['end'],last['expected']),(7,9,174+170))
        self.assertEqual(risk['points'],0)
        page = self.site.replay_detail(row['replay_id'])
        self.assertIn('Серверное время по участкам',page)
        self.assertIn('data-step="7"',page)
        self.assertIn('0,344 с',page)

    def test_timing_keeps_network_jitter_out_of_risk(self):
        site = self.site
        game = self.start()
        self.clock += 5
        self.post('scores',game)
        timeline = [[40,4,7000,10000],[80,8,13400,14400],[120,12,19000,19000]]
        with site.db() as c:
            c.execute('UPDATE snake_replays SET timeline=?',(json.dumps(timeline),))
            row, risk = next(site.scan_replays(c,self.clock))
        self.assertEqual([i['delta'] for i in risk['timing']], [3000,-2000,-1000])
        self.assertEqual([i['kind'] for i in risk['timing']], ['delay','short','short'])
        self.assertEqual(risk['points'],0)
        self.assertIn('Возможна задержка сети',site.behavior_card(risk))
        self.assertIn('Короче расчёта · 2',site.replay_detail(row['replay_id']))

    def test_timing_short_legacy_and_duplicate_checkpoints(self):
        site = self.site
        first = [50,4,8000,8250]
        self.assertEqual(site.timing_indicator(site.server_timing([]))[1],'Нет данных')
        self.assertEqual(site.server_timing([first,[70,5,12000,8100]]),[])
        single = site.server_timing([first,[50,4,8000,9500]])
        self.assertEqual(len(single),1)
        self.assertEqual(site.timing_indicator(single)[1],'Один участок')
        regular = site.server_timing([first,[100,8,15500,15520]])
        self.assertEqual(site.timing_indicator(regular)[1],'Без перепадов')

    def test_behavior_observations(self):
        site = self.site
        # Body ahead, both lateral moves clear. Moving tail and wall are not obstacles to compare.
        self.assertEqual(site.body_fork(12,(1,0),18,{13},7,5),'++')
        self.assertEqual(site.body_fork(12,(0,1),16,{17},7,5),'++')
        self.assertIsNone(site.body_fork(12,(1,0),18,{13,17},7,5))
        self.assertIsNone(site.body_fork(12,(1,0),18,{13},13,5))
        self.assertIsNone(site.body_fork(14,(1,0),18,{15},7,5))
        # Four meals followed by a U-turn towards the body and a choice of two exits.
        metrics = {}
        site.replay_snake([142,142,142,0],'0000000332212',ended_early=True,metrics=metrics)
        self.assertEqual(metrics['forks'], {'-+':[0,1]})
        self.assertEqual(metrics['long_direct'],0)

    def test_behavior_risk(self):
        site = self.site
        def stats(n):
            return dict(samples=n,early=0,bins=[0]*6+[n]+[0]*19)
        self.assertIsNone(site.input_segment(stats(20),stats(15)))
        self.assertIsNone(site.input_segment(stats(20),stats(35)))
        segment = site.input_segment(stats(40),stats(20))
        self.assertEqual(segment,[20,5])
        info = dict(choices=0,immediate=0,streak=0,segments=[segment]*3,
                    long_direct=16,forks={'++':[8,0],'+-':[0,8],'-+':[8,0]})
        features = dict(info=info,peak=5,stats=stats(60),repeat=None,windows={})
        row = dict(flags='[]',score=40,direct=36,entry='profile')
        risk = site.risk_assessment(row,features,[])
        # Overall and per-segment rhythm must not be added twice.
        self.assertEqual([w for w,_ in risk['reasons']],[25,15,10])
        self.assertEqual(risk['points'],50)
        self.assertIn('20/23',site.behavior_card(risk))
        self.assertIn('Пока нет прошлых партий',site.behavior_card(risk))
        self.assertEqual(site.risk_assessment(row,features,[features])['points'],60)
        info.update(segments=[segment]*2, forks={'++':[24,0]}, long_direct=10)
        self.assertEqual(site.risk_assessment(row,features,[])['points'],25)
        self.assertFalse(site.behavior_summary(info,40,30)['steady'])
        info.update(forks={'++':[4,4],'+-':[3,5],'-+':[5,3]})
        self.assertFalse(site.behavior_summary(info,40,30)['uniform'])

    def test_behavior_replay_and_legacy(self):
        site = self.site
        game = self.start()
        self.clock += 5
        self.post('scores',game)
        with site.db() as c:
            row, risk = next(site.scan_replays(c,self.clock))
            self.assertEqual(risk['points'],0)
            info = json.loads(row['analysis'])
            self.assertEqual(info['segments'],[])
            self.assertEqual(info['forks'],{})
            legacy = {key:info[key] for key in ('choices','immediate','streak')}
            c.execute('UPDATE snake_replays SET analysis=?',(json.dumps(legacy),))
        detail = site.replay_detail(row['replay_id'])
        self.assertIn('Мало данных',detail)
        self.assertIn('разбивка по ситуациям недоступна',detail)
        self.assertIn('0/100',detail)
        self.assertNotIn('Проверить · +',detail)

    def test_behavior_checkpoint_deltas(self):
        site = self.site
        game = self.start()
        with site.db() as c:
            for step in (1,2,3):
                n = step*16
                game['controls'] = dict(turns=n, samples=n, early=0, blocked=0,
                                        bins=[0]*6+[n]+[0]*19)
                metrics = dict(turns=n, direct=0, streak=0, choices=0, immediate=0,
                               apples=[148], outcome='exit', long_direct=0, forks={})
                site.review_snake(c,game,metrics,checkpoint=step<3,cup=False,now=self.clock)
                site.save_replay(c,game,metrics,1000,self.clock-1,self.clock,step<3)
            row, risk = next(site.scan_replays(c,self.clock))
            self.assertEqual(json.loads(row['analysis'])['segments'],[[16,5]]*3)
            self.assertIn('Одинаковый ритм', row['flags'])
            self.assertEqual(risk['points'],25)

    def test_browser_signals_and_legacy(self):
        site = self.site
        game = self.start()
        self.clock += 5
        self.post('scores',game)
        self.assertIn('не передал сводку', site.replay_detail(1))
        game = self.start()
        self.clock += 5
        signals = dict(webdriver=True, changed=True, scripts=2, holds=0,
                       peakCount=0, peakBin=0, hiddenSteps=1, hiddenTurns=0)
        self.post('scores',dict(game,signals=signals))
        self.post('scores',dict(game,signals=signals))
        detail = site.replay_detail(2)
        self.assertIn('Признаки стороннего вмешательства',detail)
        self.assertIn('WebDriver',detail)
        self.assertIn('Изменились функции игры',detail)
        self.assertIn('0/100',detail)
        self.assertIn('/admin/replay/2',site.review_queue())
        self.assertNotIn('/admin/replay/1',site.review_queue())
        with site.db() as c:
            self.assertEqual(c.execute('SELECT score FROM snake_scores').fetchall()[0][0],1)
            self.assertEqual(c.execute('SELECT count(*) FROM snake_replays').fetchone()[0],2)

    def test_browser_signal_bounds(self):
        site = self.site
        s = dict(webdriver=None, changed=False, scripts=1, holds=30,
                 peakCount=27, peakBin=3, hiddenSteps=10, hiddenTurns=3)
        self.assertTrue(site.valid_signals(s,100,30))
        self.assertEqual(len(site.signal_notes(s)),2)
        self.assertEqual(site.signal_notes(dict(s,hiddenTurns=0,peakCount=26)),[])
        for change in (dict(holds=33),dict(peakCount=31),dict(peakBin=50),dict(peakBin=True),
                       dict(hiddenSteps=101),dict(hiddenTurns=-1),dict(scripts=256),dict(changed=1),
                       dict(webdriver='true'),dict(url='private'),dict(scripts=[])):
            self.assertFalse(site.valid_signals(dict(s,**change),100,30))
        self.assertFalse(site.valid_signals(dict(s,peakCount=28),101,31,s))
        self.assertFalse(site.valid_signals(dict(s,hiddenSteps=1),101,31,s))
        self.assertTrue(site.valid_signals(dict(s,holds=31,peakCount=28),101,31,s))

    def test_browser_signals_malformed_finish_preserves_checkpoint(self):
        site = self.site
        game = self.start()
        self.clock += 10
        signals = dict(webdriver=False, changed=False, scripts=1, holds=0,
                       peakCount=0, peakBin=0, hiddenSteps=0, hiddenTurns=0)
        self.post('food',dict(game,signals=signals,moves='0000000',score=4))
        self.post('scores',dict(game,signals=dict(signals,scripts='<bad>'),
                                moves='000000000',score=5,endedEarly=False))
        with site.db() as c:
            row, risk = next(site.scan_replays(c,self.clock))
            self.assertEqual(row['score'],5)
            self.assertEqual(risk['signals'],signals)
            self.assertTrue(risk['incomplete'])
            self.assertNotIn('<bad>',row['analysis'])
            self.assertEqual(risk['points'],0)
        self.assertNotIn('/admin/replay/1',site.review_queue())
        self.assertIn('данные предыдущей проверки',site.replay_detail(1))

    def test_browser_signals_cup_accounting(self):
        site = self.site
        site.CUP_ENABLED = site.CUP_DEMO = True
        key = 'b'*64
        self.post('cup',dict(self.player,key=key,method='demo',join=True,qty=2,order='b'*32))
        run = self.post('start',dict(self.player,cupKey=key,audit=site.SNAKE_AUDIT_VERSION,spent=0))
        self.assertEqual(run['signals'],1)
        self.clock += 3
        signals = dict(webdriver=True, changed=False, scripts=None, holds=0,
                       peakCount=0, peakBin=0, hiddenSteps=0, hiddenTurns=0)
        self.post('scores',dict(self.player,runId=run['runId'],moves='0000',score=1,
                                endedEarly=True,signals=signals))
        state = self.post('cup',dict(key=key))
        self.assertEqual((state['attempts'],state['personalBest'],state['scores']),(1,1,[]))
        self.assertNotIn('signals',state)
        self.assertIn('WebDriver',site.review_queue())
        # A higher-priority replay must not hide the earlier browser warning.
        other = self.post('start',dict(self.player,cupKey=key,audit=site.SNAKE_AUDIT_VERSION,spent=1))
        self.clock += 3
        self.post('scores',dict(self.player,runId=other['runId'],moves='0000',score=1,
                                endedEarly=True,controls=dict(turns=0,blocked=1,early=0,samples=0,bins=[0]*26)))
        queue = site.review_queue()
        self.assertIn('/admin/replay/2',queue)
        self.assertIn('/admin/replay/1">Последняя пометка браузера',queue)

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

    def admin_get(self, auth='', ip='192.0.2.1', path='/admin', forwarded=''):
        env = dict(PATH_INFO=path, REQUEST_METHOD='GET', HTTP_AUTHORIZATION=auth,
                   HTTP_X_REAL_IP=ip, REMOTE_ADDR='127.0.0.1', HTTP_X_FORWARDED_FOR=forwarded)
        env['wsgi.input'] = io.BytesIO()
        result = []
        self.site.application(env, lambda status, headers: result.extend([int(status[:3]), dict(headers)]))
        return result

    def test_admin_lockout(self):
        self.site.ADMIN = 'test'
        good = 'Basic YWRtaW46dGVzdA=='
        bad = 'Basic YWRtaW46YmFk'
        for _ in range(4):
            self.assertEqual(self.admin_get()[0], 401)
        self.assertEqual(self.admin_get(bad)[0], 401)
        self.assertEqual(self.admin_get(good)[0], 200)
        self.assertEqual(self.admin_get(bad)[0], 401)
        self.clock += 890
        self.assertEqual(self.admin_get(bad, path='/admin/stats')[0], 401)
        code, headers = self.admin_get(bad, path='/admin/backups', forwarded='192.0.2.8')
        self.assertEqual((code, headers['Retry-After']), (429, '900'))
        self.clock += 899
        self.assertEqual(self.admin_get(good, ip='192.0.2.2')[0], 200)
        self.assertEqual(self.admin_get(good, path='/admin/export.csv')[0], 429)
        self.assertEqual(self.admin_get(path='/')[0], 200)
        self.clock += 1
        self.assertEqual(self.admin_get(good)[0], 200)

    def test_admin_concurrent_failures(self):
        self.site.ADMIN = 'test'
        self.site.daily_backup()
        self.assertEqual(self.admin_get('Basic bad')[0], 401)
        self.clock += 901
        with ThreadPoolExecutor(4) as pool:
            codes = list(pool.map(lambda i: self.admin_get('Basic bad')[0], range(4)))
        self.assertCountEqual(codes, [401, 401, 429, 429])

    def test_delete_unused_profile(self):
        import re
        from urllib.parse import urlencode
        site = self.site
        site.ADMIN = 'test'
        site.CUP_ENABLED = site.CARD_ENABLED = True
        order = dict(self.player, key='a'*64, method='card', join=True, qty=1, order='b'*32)
        label = self.post('cup', order)['label']
        with site.db() as c:
            c.execute('INSERT INTO cup_controls(entry,adjustment) SELECT key_hash,1 FROM cup_entries')
        path = '/admin/player/1'
        def request(fields=None, auth=True):
            body = urlencode(fields or {}).encode()
            headers = {'Content-Type':'application/x-www-form-urlencoded','Content-Length':str(len(body))}
            if auth:
                headers['Authorization'] = 'Basic YWRtaW46dGVzdA=='
            return site.SiteRequest(path, headers, io.BytesIO(body)).dispatch('POST' if fields else 'GET')
        def token(response):
            self.assertEqual(response[0], 200)
            return re.search('name="token" value="([^"]+)"', response[2].decode())[1]
        preview = dict(action='delete', step='preview', token=token(request()))
        apply = dict(action='delete', step='apply', reason='Дубликат', token=token(request(preview)))
        self.assertEqual(request(apply, False)[0], 401)
        self.assertEqual(request(dict(apply,token=preview['token']))[0], 409)
        with patch.object(site, 'save_backup', side_effect=site.BackupError('test')):
            self.assertEqual(request(apply)[0], 503)
        self.assertEqual(request(apply)[0], 303)
        self.assertEqual(request(apply)[0], 404)
        self.assertTrue(any(site.backup_kind(f)=='before' for f in site.backup_files()))
        self.assertEqual(self.post('cup',dict(order, order='c'*32))['attempts'], 0)
        with site.db() as c:
            site.credit(c,'late',label,1547,1500,'card')
            self.assertEqual(c.execute('SELECT accepted FROM cup_payments').fetchone()[0], 0)
            self.assertIn('Дубликат', site.journal_page(c, None, 2**63-1))
        self.assertEqual(request(apply)[0],409)
        preview['token'] = token(request())
        apply['token'] = token(request(preview))
        with site.db() as c:
            current = c.execute('SELECT label FROM cup_entries').fetchone()[0]
            site.credit(c,'new',current,1547,1500,'card')
        self.assertEqual(request(apply)[0],409)
        self.assertNotIn('Удалить профиль',request()[2].decode())
        self.assertEqual(self.post('cup',dict(key=order['key']))['attempts'],1)

    def test_played_profile_protected(self):
        with self.site.db() as c:
            c.execute("INSERT INTO cup_entries(key_hash) VALUES('test')")
            c.execute("INSERT INTO cup_rounds VALUES('game','test')")
            player = self.site.cup_player(c,1)
            self.assertFalse(player['deletable'])
            with self.assertRaises(ValueError):
                self.site.player_change(c,player,dict(action='delete'))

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
        for title, total in [('Оплачено онлайн','92,33'), ('Получено онлайн','89,50'), ('Комиссии','2,83'),
                             ('Призовой фонд','75,00'), ('На проверке','14,50')]:
            self.assertIn(f'<dt>{title}</dt><dd>{total} ₽</dd>', result)

    def test_deferred_orders_and_rename(self):
        site = self.site
        site.CUP_ENABLED = True
        site.CUP_END = self.clock + 1000
        key = 'b'*64
        request = dict(self.player, key=key, requestCash=True)
        pending = self.post('cup', request)
        self.assertEqual((pending['cashAccess'],pending['attempts'],pending['total']), ('pending',0,0))
        order = dict(self.player, key=key, join=True, method='cash', qty=2,
                     order='a'*32, confirmCash=3000)
        self.post('cup', order, 400)
        with site.db() as c:
            p = site.cup_player(c, pending['profileId'])
            _, query, args, _, _ = site.player_change(c, p, dict(action='cash_access', status='approved'))
            c.execute(query, args)
        for _ in range(2):
            state = self.post('cup', order)
            self.assertEqual((state['attempts'],state['cashDue'],state['total']), (2,3000,3000))
        self.post('cup', dict(order,order='b'*32), 400)
        self.assertEqual(self.post('cup', request)['cashAccess'], 'approved')
        run = self.post('start',dict(self.player,cupKey=key,spent=0,audit=site.SNAKE_AUDIT_VERSION))
        self.clock += 2
        self.post('scores',dict(self.player,runId=run['runId'],moves='0000',score=1,endedEarly=True))
        rename = dict(key=key,rename=True,firstName='Новое',lastName='Имя',
                      previousFirst=self.player['firstName'],previousLast=self.player['lastName'])
        self.post('cup', dict(rename,firstName='1'),400)
        updated = self.post('cup', rename)
        self.post('cup', dict(rename,firstName='Другое'),400)
        self.assertEqual((updated['firstName'],updated['lastName'],updated['profileId']),
                         ('Новое','Имя',pending['profileId']))
        self.assertEqual((updated['attempts'],updated['personalBest'],updated['cashDue']), (1,1,3000))
        with site.db() as c:
            self.assertEqual(c.execute('SELECT count(*) FROM cup_payments').fetchone()[0],0)
        self.clock = site.CUP_END-600
        self.post('cup',dict(order,order='c'*32,confirmCash=6000),400)
        self.clock = site.CUP_END
        final = self.post('cup',dict(key=key))
        self.assertTrue(final['scores'][0]['mine'])
        self.assertEqual((final['cashDue'],final['deferred'],final['total']), (0,3000,3000))

    def test_deferred_settlement(self):
        site = self.site
        site.CUP_ENABLED = True
        site.CUP_END = self.clock + 1000
        key = 'b'*64
        pending = self.post('cup',dict(self.player,key=key,requestCash=True))
        def change(**fields):
            with site.db() as c:
                p = site.cup_player(c,pending['profileId'])
                _,query,args,_,_ = site.player_change(c,p,fields)
                c.execute(query,args)
        change(action='cash_access',status='approved')
        self.post('cup',dict(self.player,key=key,join=True,method='cash',qty=3,
                             order='a'*32,confirmCash=4500))
        change(action='cash_access',status='denied')
        self.assertEqual(self.post('cup',dict(key=key))['attempts'],3)
        with self.assertRaises(ValueError):
            change(action='settle')
        with site.db() as c:
            c.execute("""INSERT INTO cup_entries(key_hash,label,first,last,created,score,achieved)
                         VALUES('winner','other','Другой','Игрок',?,5,?)""",(self.clock,self.clock))
        self.clock = site.CUP_END
        self.assertEqual(self.post('cup',dict(key=key))['cashDue'],4500)
        change(action='settle')
        state = self.post('cup',dict(key=key))
        self.assertEqual((state['cashDue'],state['cashSettled'],state['total']), (0,4500,4500))
        with self.assertRaises(ValueError):
            change(action='settle')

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
