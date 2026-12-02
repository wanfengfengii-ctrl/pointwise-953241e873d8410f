import json
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from service.http import serve_http
from service.routes import build_routes
from service.seed import load_workday_sample


def _request(port: int, method: str, path: str, body=None) -> dict:
    connection = HTTPConnection('127.0.0.1', port, timeout=5)
    try:
        payload = None if body is None else json.dumps(body)
        connection.request(method, path, payload, {'Content-Type': 'application/json'})
        response = connection.getresponse()
        result = json.loads(response.read())
        if response.status >= 400:
            raise RuntimeError(f'{method} {path} 失败，HTTP {response.status}，{result}')
        return result
    finally:
        connection.close()


def run_workday(port: int, old: str) -> dict:
    def post(path, **body):
        return _request(port, 'POST', path, body)

    def get(path):
        return _request(port, 'GET', path)

    recording_ids = ['new-a', 'new-bc', 'new-d']
    proof = post('/proofs', edition_id='corrected', recording_ids=recording_ids)
    assert proof['total_ms'] == 1320 and proof['issues'] == []
    new = post('/releases', edition_id='corrected', recording_ids=recording_ids)['release_id']
    base = '/shows/morning-tour'
    post('/shows', show_id='morning-tour', release_id=old)
    for action, op in [('queue', 'queue-ab'), ('play', 'play-ab')]:
        post(base + '/play', operation_id=op, action=action)
    correction = post(
        base + '/corrections', request_id='morning-d', old_release_id=old,
        new_release_id=new, first_changed_unit='d',
    )
    assert correction['status'] == 'pending'
    for action, op in [('queue', 'queue-c'), ('play', 'play-c'), ('queue', 'queue-d')]:
        post(base + '/play', operation_id=op, action=action)
    assert get(base + '/corrections/morning-d')['status'] == 'pending'
    post(base + '/play', operation_id='play-d', action='play')
    receipt = get(base + '/corrections/morning-d')
    assert (receipt['status'], receipt['cut'], receipt['first_sequence']) == ('succeeded', 3, 3)
    closed = post(base + '/close')
    review = get('/reviews/' + closed['close_id'])
    expected = {'recordings': ['old-ab', 'old-c', 'new-d'], 'coverage': list('abcd'), 'total_ms': 1350}
    actual = {
        'recordings': [entry['recording_id'] for entry in review['entries']],
        'coverage': review['coverage'], 'total_ms': review['total_ms'],
    }
    assert actual == expected
    assert [entry['release_id'] for entry in review['entries']] == [old, old, new]
    print('POINTWISE_SCENARIO ' + json.dumps({
        'case_id': 'v8.mixed_review',
        'input': {'old': [['a', 'b'], ['c'], ['d']], 'new': [['a'], ['b', 'c'], ['d']], 'first_changed': 'd'},
        'expected': {'cut': 3, 'first_sequence': 3},
        'actual': {'cut': receipt['cut'], 'first_sequence': receipt['first_sequence']},
        'downstream_expected': expected, 'downstream_actual': actual,
        'code_paths': ['edit/corrections.py', 'play/splice.py', 'play/advance.py', 'show/close.py', 'review/listening.py'],
        'oracle': '旧 a、b 两单元及旧 c 播完后首次进入新稿。整段时长手加 600 + 400 + 350。',
    }, ensure_ascii=False))
    return {'proof_total_ms': proof['total_ms'], 'correction': receipt, 'review': review}


def main() -> None:
    with TemporaryDirectory(prefix='oral-history-demo-') as directory:
        routes = build_routes(Path(directory))
        sample = load_workday_sample(routes.editor)
        repeated = load_workday_sample(routes.editor)
        assert sample.installed and not repeated.installed and sample.releases == repeated.releases
        with serve_http(routes) as server:
            worker = Thread(target=server.serve_forever, kwargs={'poll_interval': 0.05})
            worker.start()
            try:
                results = run_workday(server.server_port, sample.releases['original'])
            finally:
                server.shutdown()
                worker.join()
        print(json.dumps(results, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
