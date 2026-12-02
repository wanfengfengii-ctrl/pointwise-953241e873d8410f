import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from service.routes import RouteTable, build_routes, dispatch_request
from service.seed import load_workday_sample
from source.units import BusinessError


class JsonRequestHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        self._handle('GET')

    def do_POST(self) -> None:
        self._handle('POST')

    def _handle(self, method: str) -> None:
        try:
            if method == 'GET' and self.path == '/health':
                status, payload = 200, {'status': 'ready'}
            else:
                body = self._body() if method == 'POST' else {}
                status, payload = dispatch_request(self.server.routes, method, self.path, body)
        except BusinessError as error:
            status, payload = error.status, error.payload
        try:
            self.send_json(status, payload)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    def _body(self) -> dict:
        try:
            size = int(self.headers.get('Content-Length', '0'))
        except ValueError as error:
            raise BusinessError(400, 'invalid_content_length') from error
        if size < 0 or size > 1_048_576 or self.headers.get('Transfer-Encoding'):
            raise BusinessError(400, 'invalid_content_length')
        if not size:
            return {}
        try:
            payload = json.loads(self.rfile.read(size).decode('utf-8'))
        except (UnicodeError, ValueError, RecursionError) as error:
            raise BusinessError(400, 'invalid_json') from error
        if not isinstance(payload, dict):
            raise BusinessError(400, 'expected_json_object')
        return payload

    def send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=True, allow_nan=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args) -> None:
        pass


def serve_http(
    routes: RouteTable, port: int = 0, handler=JsonRequestHandler, *, host: str = '127.0.0.1',
) -> ThreadingHTTPServer:
    if host != '127.0.0.1':
        raise ValueError('HTTP service requires the loopback host')
    server = ThreadingHTTPServer((host, port), handler)
    server.routes = routes
    return server


def main() -> None:
    parser = argparse.ArgumentParser(description='滨河市民口述史展导览服务')
    parser.add_argument('--data-dir', type=Path, required=True)
    parser.add_argument('--host', choices=('127.0.0.1',), default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--sample', action='store_true')
    parser.add_argument('--policy', choices=('local', 'hall-a'), default='local')
    args = parser.parse_args()
    routes = build_routes(args.data_dir, policy=args.policy)
    if args.sample:
        result = load_workday_sample(routes.editor)
        print(json.dumps({'sample_id': result.sample_id, 'releases': result.releases}), flush=True)
    with serve_http(routes, args.port, host=args.host) as server:
        print(f'http://127.0.0.1:{server.server_port}', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    main()
