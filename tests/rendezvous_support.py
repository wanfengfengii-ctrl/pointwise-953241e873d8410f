"""双厅测试夹具：发行端与两厅各自独立 SQLite 库，全部走真实 HTTP。"""
from hall_fixture import Site
from service.seed import load_workday_sample
from service.http import serve_http
from service.routes import build_routes
from tests.support import ReplyControlHandler
from threading import Thread


class PolicySite(Site):
    def __init__(self, directory, policy='local'):
        super().__init__(directory)
        self.policy = policy

    def start(self):
        if self.server is not None:
            raise RuntimeError('site is already running')
        server = serve_http(build_routes(self.directory, policy=self.policy),
                            handler=ReplyControlHandler)
        server.hold_reply = None
        worker = Thread(target=server.serve_forever, kwargs={'poll_interval': 0.02}, daemon=True)
        worker.start()
        self.server, self.worker = server, worker


class RendezvousCase:
    policy = 'local'

    def open_halls(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        directory = TemporaryDirectory(prefix='oral-history-rv-')
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        sites = {name: PolicySite(root / name, self.policy) for name in ('issuer', 'A', 'B')}
        releases = load_workday_sample(build_routes(sites['issuer'].directory, self.policy).editor).releases
        for site in sites.values():
            site.start()
            self.addCleanup(site.stop)
        return sites, releases

    def install_pair(self, sites, releases, *, show_id='rv', stops=('c',),
                     edition_a='original', edition_b='corrected', request_id='iss-1'):
        issuer = sites['issuer']
        status, payload = issuer.request('POST', '/rendezvous/issue', {
            'request_id': request_id, 'show_id': show_id,
            'releases': {'A': releases[edition_a], 'B': releases[edition_b]},
            'stops': list(stops),
        })
        assert status == 201, (status, payload)
        packet = payload['packet']
        for hall in ('A', 'B'):
            status, body = sites[hall].request('POST', '/rendezvous/install', {
                'request_id': f'in-{hall}', 'hall': hall, 'packet': packet,
            })
            assert status == 201, (status, body)
        return packet

    @staticmethod
    def play(site, show_id, qop, pop):
        status, body = site.request('POST', f'/shows/{show_id}/play',
                                    {'operation_id': qop, 'action': 'queue'})
        assert status == 200, (status, body)
        status, body = site.request('POST', f'/shows/{show_id}/play',
                                    {'operation_id': pop, 'action': 'play'})
        assert status == 200, (status, body)
        return body

    @staticmethod
    def transfer(src, dst, show_id, kind, segment, request_id, *, hall=None):
        status, payload = src.request('GET', f'/shows/{show_id}/rendezvous')
        assert status == 200, (status, payload)
        pieces = [o['piece'] for o in payload['outgoing']
                  if o['kind'] == kind and o['segment'] == segment]
        if hall is not None:
            pieces = [piece for piece in pieces if piece['body']['hall'] == hall]
        assert pieces, (kind, segment, hall)
        status, body = dst.request('POST', f'/shows/{show_id}/rendezvous',
                                   {'request_id': request_id, 'piece': pieces[0]})
        return status, body

    @staticmethod
    def progress(site, show_id):
        status, payload = site.request('GET', f'/shows/{show_id}/rendezvous')
        assert status == 200, (status, payload)
        return payload
