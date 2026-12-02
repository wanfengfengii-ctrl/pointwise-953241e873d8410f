import json
import unittest
from http.client import HTTPConnection
from itertools import count
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.parse import quote

from service.http import JsonRequestHandler, serve_http
from service.routes import build_routes
from service.seed import load_workday_sample


class ReplyControlHandler(JsonRequestHandler):
    def send_json(self, status: int, payload: dict) -> None:
        if self.server.hold_reply == (self.command, self.path):
            self.server.hold_reply = None
            self.close_connection = True
            return
        super().send_json(status, payload)


class LiveShowCase(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory(prefix='oral-history-test-')
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.server = None
        self.worker = None
        self.operation_numbers = count(1)
        self.routes = build_routes(self.directory)
        self.sample = load_workday_sample(self.routes.editor)
        self._start_http()
        self.addCleanup(self.stop_http)

    def _start_http(self):
        self.server = serve_http(self.routes, handler=ReplyControlHandler)
        self.server.hold_reply = None
        self.worker = Thread(target=self.server.serve_forever, kwargs={'poll_interval': 0.02})
        self.worker.start()

    def stop_http(self):
        if self.server is None:
            return
        self.server.shutdown()
        self.worker.join(timeout=5)
        self.server.server_close()
        self.assertFalse(self.worker.is_alive())
        self.server = None
        self.worker = None

    def reopen(self):
        self.stop_http()
        self.routes = build_routes(self.directory)
        self._start_http()

    def request(self, method, path, body=None):
        client = HTTPConnection('127.0.0.1', self.server.server_port, timeout=5)
        try:
            payload = None if body is None else json.dumps(body)
            client.request(method, path, payload, {'Content-Type': 'application/json'})
            response = client.getresponse()
            return response.status, json.loads(response.read())
        finally:
            client.close()

    def call(self, method, path, body=None, *, status=200):
        actual, payload = self.request(method, path, body)
        self.assertEqual(actual, status, (method, path, payload))
        return payload

    def load(self, show='tour', edition='original'):
        return self.call('POST', '/shows', {'show_id': show, 'release_id': self.sample.releases[edition]}, status=201)

    def show_path(self, show='tour'):
        return '/shows/' + quote(show, safe='')

    def advance(self, action, *, show='tour', op=None, status=200):
        op = op if op is not None else f'op-{next(self.operation_numbers)}'
        return self.call('POST', self.show_path(show) + '/play', {'action': action, 'operation_id': op}, status=status)

    def play_next(self, show='tour'):
        self.advance('queue', show=show)
        return self.advance('play', show=show)['segment']

    def status(self, show='tour'):
        return self.call('GET', self.show_path(show))

    def correction_body(self, old='original', new='corrected', first='d', request='change'):
        return {
            'request_id': request, 'old_release_id': self.sample.releases[old],
            'new_release_id': self.sample.releases[new], 'first_changed_unit': first,
        }

    def correct(self, body=None, *, show='tour', status=200):
        return self.call('POST', self.show_path(show) + '/corrections', body or self.correction_body(), status=status)

    def receipt(self, show='tour', request='change'):
        return self.call('GET', self.show_path(show) + '/corrections/' + quote(request, safe=''))

    def close(self, show='tour', *, status=200):
        return self.call('POST', self.show_path(show) + '/close', {}, status=status)

    def review(self, close_id, *, status=200):
        return self.call('GET', '/reviews/' + quote(close_id, safe=''), status=status)


def report_case(case_id, given, expected, actual, downstream_expected, downstream_actual, code_paths, oracle):
    print('POINTWISE_SCENARIO ' + json.dumps({
        'case_id': case_id, 'input': given, 'expected': expected, 'actual': actual,
        'downstream_expected': downstream_expected, 'downstream_actual': downstream_actual,
        'code_paths': code_paths, 'oracle': oracle,
    }, ensure_ascii=False), flush=True)
