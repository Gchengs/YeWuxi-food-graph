import contextlib
import http.client
import importlib.util
import io
import json
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
SURVEY_APP = ROOT / 'tools/survey/app.py'


def load_survey_module():
    spec = importlib.util.spec_from_file_location('wuxi_survey_app', SURVEY_APP)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class SurveyServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.module = load_survey_module()
        cls.temp = tempfile.TemporaryDirectory()
        cls.module.DATA_DIR = cls.temp.name
        cls.module.DB_PATH = str(Path(cls.temp.name) / 'survey.db')
        cls.module.init_db()
        cls.httpd = ThreadingHTTPServer(('127.0.0.1', 0), cls.module.SurveyHandler)
        cls.port = cls.httpd.server_port
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(5)
        cls.temp.cleanup()

    def setUp(self):
        self.module.clear_submissions()

    def request(self, method, path, body=None, headers=None, conn=None):
        own = conn is None
        conn = conn or http.client.HTTPConnection('127.0.0.1', self.port, timeout=5)
        raw = json.dumps(body, ensure_ascii=False).encode('utf-8') if isinstance(body, (dict, list)) else body
        hdrs = {'Content-Type': 'application/json', **(headers or {})}
        with contextlib.redirect_stdout(io.StringIO()):
            conn.request(method, path, body=raw, headers=hdrs)
            resp = conn.getresponse()
            data = resp.read()
            status = resp.status
            resp_headers = dict(resp.getheaders())
        if own:
            conn.close()
        return status, data, resp_headers

    def valid_answers(self, text='建议增加停车场信息'):
        out = {}
        for q in self.module.QUESTIONS:
            if q['type'] == 'single':
                out[str(q['id'])] = q['options'][0]
            elif q['type'] == 'multi':
                out[str(q['id'])] = [q['options'][0]]
            else:
                out[str(q['id'])] = text
        return out

    def test_login_non_ascii_and_malformed_body_return_401(self):
        status, data, _ = self.request('POST', '/api/login', {'password': '密码'})
        self.assertEqual((status, json.loads(data)['ok']), (401, False))
        for body in ([1, 2], 'str', None, {'password': 123}):
            status, data, _ = self.request('POST', '/api/login', body)
            self.assertEqual(status, 401, body)

    def test_non_ascii_admin_password_env_works_and_wrong_password_is_401(self):
        original = self.module.ADMIN_PASSWORD
        self.addCleanup(setattr, self.module, 'ADMIN_PASSWORD', original)
        self.module.ADMIN_PASSWORD = '夜无锡密码'
        status, data, _ = self.request('POST', '/api/login', {'password': '夜无锡密码'})
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(data)['ok'])
        status, _, _ = self.request('GET', '/api/stats?pwd=' + quote('错误密码'))
        self.assertEqual(status, 401)
        status, _, _ = self.request('GET', '/api/stats?pwd=' + quote('夜无锡密码'))
        self.assertEqual(status, 200)

    def test_keepalive_connection_not_poisoned_by_unread_body(self):
        conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=5)
        try:
            status, _, _ = self.request('POST', '/api/nope', {'pad': 'x' * 500}, conn=conn)
            self.assertEqual(status, 404)
            status, data, _ = self.request('GET', '/api/questions', conn=conn)
            self.assertEqual(status, 200)
            self.assertTrue(json.loads(data)['ok'])

        finally:
            conn.close()

        # 超大体（>64KB）不排干、直接关连接；Windows 下未读数据会触发 RST，
        # 客户端可能读到 401 也可能收到连接中止，二者都说明连接已关闭且服务端未崩溃。
        oversize = http.client.HTTPConnection('127.0.0.1', self.port, timeout=5)
        try:
            try:
                status, _, _ = self.request('POST', '/api/login', b' ' * 70000, conn=oversize)
                self.assertIn(status, (400, 401, 413))
            except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError, http.client.BadStatusLine):
                pass
        finally:
            oversize.close()

        # 超大体被拒绝后，新连接必须仍能正常服务
        status, _, _ = self.request('GET', '/api/questions')
        self.assertEqual(status, 200)

    def test_clear_requires_admin_and_stats_update(self):
        status, _, _ = self.request('POST', '/api/submit', {'answers': self.valid_answers()})
        self.assertEqual(status, 200)
        status, data, _ = self.request('GET', '/api/stats', headers={'X-Admin-Password': self.module.ADMIN_PASSWORD})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(data)['stats']['total'], 1)

        self.assertEqual(self.request('POST', '/api/clear', {})[0], 401)
        status, data, _ = self.request('POST', '/api/clear', {}, headers={'X-Admin-Password': self.module.ADMIN_PASSWORD})
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(data)['ok'])
        self.assertEqual(self.module.submission_count(), 0)

    def test_export_csv_escapes_formula_and_ip_uses_valid_address(self):
        status, _, _ = self.request('POST', '/api/submit', {'answers': self.valid_answers('=1+1')},
                                    headers={'X-Forwarded-For': '=2+3'})
        self.assertEqual(status, 200)
        status, data, _ = self.request('GET', '/api/export', headers={'X-Admin-Password': self.module.ADMIN_PASSWORD})
        self.assertEqual(status, 200)
        import csv
        rows = list(csv.reader(io.StringIO(data.decode('utf-8-sig'))))
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1][2], '127.0.0.1')
        self.assertEqual(rows[1][-1], "'=1+1")

    def test_resolve_client_ip_and_csv_safe_rules(self):
        m = self.module
        self.assertEqual(m.resolve_client_ip('192.168.1.20', '1.2.3.4'), '192.168.1.20')
        self.assertEqual(m.resolve_client_ip('127.0.0.1', '203.0.113.5, 10.0.0.1'), '203.0.113.5')
        self.assertEqual(m.resolve_client_ip('127.0.0.1', 'not-an-ip'), '127.0.0.1')
        for bad in ('=SUM(A1)', '+1', '-1+1', '@cmd', '  =1', '\tx'):
            self.assertTrue(m.csv_safe(bad).startswith("'"), bad)
        self.assertEqual(m.csv_safe('正常建议'), '正常建议')


if __name__ == '__main__':
    unittest.main()
