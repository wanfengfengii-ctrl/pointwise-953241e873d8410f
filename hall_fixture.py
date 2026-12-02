import json
from contextlib import ExitStack, contextmanager
from functools import partial
from http.client import HTTPConnection, RemoteDisconnected
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from service.http import serve_http
from service.routes import build_routes
from service.seed import load_workday_sample
from tests.support import ReplyControlHandler


class Site:
    def __init__(self, directory):
        self.directory = directory
        self.server = None
        self.worker = None

    def start(self):
        if self.server is not None:
            raise RuntimeError("site is already running")
        server = serve_http(build_routes(self.directory), handler=ReplyControlHandler)
        server.hold_reply = None
        worker = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        try:
            worker.start()
        except BaseException:
            server.server_close()
            raise
        self.server, self.worker = server, worker

    def stop(self):
        if self.server is None:
            return
        server, worker = self.server, self.worker
        self.server, self.worker = None, None
        try:
            server.shutdown()
        finally:
            server.server_close()
            worker.join(timeout=5)
        if worker.is_alive():
            raise RuntimeError("site server did not stop")

    def reopen(self):
        self.stop()
        self.start()

    def request(self, method, path, body=None):
        if self.server is None:
            raise RuntimeError("site is stopped")
        client = HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        try:
            data = None if body is None else json.dumps(body)
            client.request(method, path, data, {"Content-Type": "application/json"})
            response = client.getresponse()
            return response.status, json.loads(response.read())
        finally:
            client.close()

    def defer_post(self, path, body):
        return partial(self.request, "POST", path, json.loads(json.dumps(body)))

    def lose_reply(self, path, body):
        if self.server is None:
            raise RuntimeError("site is stopped")
        self.server.hold_reply = ("POST", path)
        try:
            self.request("POST", path, body)
        except RemoteDisconnected:
            return
        finally:
            self.server.hold_reply = None
        raise AssertionError((path, "expected a dropped response"))


@contextmanager
def open_workday(*, ordinary_halls=False):
    with TemporaryDirectory(prefix="oral-history-halls-") as directory, ExitStack() as cleanup:
        sites = {name: Site(Path(directory) / name) for name in ("issuer", "A", "B")}
        releases = load_workday_sample(build_routes(sites["issuer"].directory).editor).releases
        if ordinary_halls:
            for hall in ("A", "B"):
                load_workday_sample(build_routes(sites[hall].directory).editor)
        for site in sites.values():
            site.start()
            cleanup.callback(site.stop)
        yield sites, releases


def call(site, method, path, body=None, *, expected=200):
    status, payload = site.request(method, path, body)
    if status != expected:
        raise AssertionError((method, path, expected, status, payload))
    return payload


def advance(site, action, number):
    return call(site, "POST", "/shows/control/play", {"operation_id": f"{action}-{number}", "action": action})


def verify_ordinary_halls():
    with open_workday(ordinary_halls=True) as (sites, releases):
        for site in sites.values():
            assert call(site, "GET", "/health") == {"status": "ready"}
        a, b = sites["A"], sites["B"]
        for site, edition in ((a, "original"), (b, "corrected")):
            call(site, "POST", "/shows", {"show_id": "control", "release_id": releases[edition]}, expected=201)
        sites["issuer"].stop()
        for number in (1, 2):
            advance(a, "queue", number)
            advance(a, "play", number)
        advance(b, "queue", 1)
        advance(b, "play", 1)
        advance(b, "queue", 2)
        assert advance(a, "queue", 3)["segment"]["recording"]["recording_id"] == "old-d"
        advance(a, "play", 3)
        assert call(b, "GET", "/shows/control")["played_units"] == 1
        receipt = call(a, "POST", "/shows/control/close", {})
        review_path = "/reviews/" + receipt["close_id"]
        review = call(a, "GET", review_path)
        assert review["total_ms"] == 1300

        body = {"operation_id": "play-2", "action": "play"}
        retry = b.defer_post("/shows/control/play", body)
        b.lose_reply("/shows/control/play", body)
        assert call(b, "GET", "/shows/control")["played_units"] == 3
        b.reopen()
        status, playback = retry()
        assert status == 200 and playback["segment"]["sequence"] == 2
        progress = call(b, "GET", "/shows/control")
        assert [entry["recording"]["recording_id"] for entry in progress["played"]] == ["new-a", "new-bc"]
        assert not progress["pending"]
        a.reopen()
        assert call(a, "GET", review_path) == review
        print(json.dumps({"case": "v1_ordinary_halls", "A_total_ms": review["total_ms"],
                          "B_recovered_sequence": playback["segment"]["sequence"]}))


def verify_rendezvous(policy="local"):
    """双厅分段导览演练：发行端停机、202 待件、失答复领与两厅场册。"""
    import json
    from tests.rendezvous_support import PolicySite
    from tempfile import TemporaryDirectory

    with TemporaryDirectory(prefix="oral-history-rv-") as directory:
        root = Path(directory)
        sites = {name: PolicySite(root / name, policy) for name in ("issuer", "A", "B")}
        releases = load_workday_sample(
            build_routes(sites["issuer"].directory, policy).editor
        ).releases
        for site in sites.values():
            site.start()
        try:
            issuer, a, b = sites["issuer"], sites["A"], sites["B"]
            status, issued = issuer.request("POST", "/rendezvous/issue", {
                "request_id": "iss-1", "show_id": "rv",
                "releases": {"A": releases["original"], "B": releases["corrected"]},
                "stops": ["c"],
            })
            assert status == 201, (status, issued)
            assert issuer.request("POST", "/rendezvous/issue", {
                "request_id": "iss-1", "show_id": "rv-bad",
                "releases": {"A": releases["original"], "B": releases["corrected"]},
                "stops": ["b"],
            })[0] == 422
            packet = issued["packet"]
            for hall in ("A", "B"):
                status, body = sites[hall].request("POST", "/rendezvous/install", {
                    "request_id": f"in-{hall}", "hall": hall, "packet": packet})
                assert status == 201, body
            issuer.stop()

            def play(site, qop, pop):
                call(site, "POST", "/shows/rv/play",
                     {"operation_id": qop, "action": "queue"})
                return call(site, "POST", "/shows/rv/play",
                            {"operation_id": pop, "action": "play"})

            play(a, "q-ab", "p-ab")
            play(a, "q-c", "p-c")
            play(b, "q-a", "p-a")
            assert a.request("POST", "/shows/rv/play",
                             {"operation_id": "q-d", "action": "queue"})[0] == 202
            call(b, "POST", "/shows/rv/play", {"operation_id": "q-bc", "action": "queue"})
            b.lose_reply("/shows/rv/play", {"operation_id": "p-bc", "action": "play"})
            assert call(b, "GET", "/shows/rv")["played_units"] == 3
            b.reopen()
            assert call(b, "POST", "/shows/rv/play",
                        {"operation_id": "p-bc", "action": "play"})["segment"]["sequence"] == 2

            def transfer(src, dst, segment, request_id, hall):
                outgoing = call(src, "GET", "/shows/rv/rendezvous")["outgoing"]
                piece = next(o["piece"] for o in outgoing
                             if o["kind"] == "completion" and o["segment"] == segment
                             and o["piece"]["body"]["hall"] == hall)
                return call(dst, "POST", "/shows/rv/rendezvous",
                            {"request_id": request_id, "piece": piece})

            transfer(b, a, 1, "bx1", "B")
            transfer(a, b, 1, "ax1", "A")
            if policy == "hall-a":
                grant = next(o["piece"] for o in call(a, "GET", "/shows/rv/rendezvous")["outgoing"]
                             if o["kind"] == "grant")
                a.stop()
                assert b.request("POST", "/shows/rv/play",
                                 {"operation_id": "q-d", "action": "queue"})[0] == 202
                a.start()
                assert call(b, "POST", "/shows/rv/rendezvous",
                            {"request_id": "g1", "piece": grant})["status"] == "accepted"
                a.stop()
            call(b, "POST", "/shows/rv/play", {"operation_id": "q-d", "action": "queue"})
            call(b, "POST", "/shows/rv/play", {"operation_id": "p-d", "action": "play"})
            if policy == "hall-a":
                a.start()
            play(a, "q-d", "p-d")
            transfer(b, a, 2, "bx2", "B")
            transfer(a, b, 2, "ax2", "A")
            close_id = call(a, "POST", "/shows/rv/close", {})["close_id"]
            review = call(a, "GET", "/reviews/" + close_id)
            totals = {hall: review["halls"][hall]["total_ms"] for hall in ("A", "B")}
            assert totals == {"A": 1300, "B": 1320}, totals
            assert {e["hall"]: e["sequence"]
                    for e in review["rendezvous"][0]["evidence"]} == {"A": 2, "B": 2}
            a.reopen()
            assert call(a, "GET", "/reviews/" + close_id) == review
            print(json.dumps({"case": f"rendezvous_{policy}", "totals": totals},
                             ensure_ascii=False))
        finally:
            for site in sites.values():
                if site.server is not None:
                    site.stop()


if __name__ == "__main__":
    verify_ordinary_halls()
    verify_rendezvous("local")
    verify_rendezvous("hall-a")
