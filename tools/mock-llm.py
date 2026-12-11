#!/usr/bin/env python3
"""A fake OpenAI-compatible model for driving the web app without a key.

    python3 tools/mock-llm.py --always look          # the same command for ever
    python3 tools/mock-llm.py --always wait --log-prompt

Point the app at http://127.0.0.1:8412/v1 with provider "Custom" and any key. `--always` is how the
repetition guard is exercised: the game answers the same thing (plus, in Lost Pig, a random minivan),
and the app has to notice anyway. `--log-prompt` prints each request's last user message, so you can
see the NOTE: lines the model is actually being given.
"""
import argparse
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

CORS = {
    'Access-Control-Allow-Origin': '*',
    'Access-Control-Allow-Headers': '*',
    'Access-Control-Allow-Methods': '*',
}

ARGS: argparse.Namespace | None = None


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, fmt, *args):
        pass

    def _cors(self):
        for key, value in CORS.items():
            self.send_header(key, value)

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.send_header('Content-Length', '0')
        self.end_headers()

    def do_GET(self):
        body = json.dumps({'object': 'list', 'data': [{'id': 'mock-1'}]}).encode()
        self.send_response(200)
        self._cors()
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        length = int(self.headers.get('Content-Length') or 0)
        raw = self.rfile.read(length)
        if ARGS.log_prompt:
            try:
                messages = json.loads(raw).get('messages') or []
                last = (messages[-1] or {}).get('content', '')
                notes = [ln for ln in last.splitlines() if ln.startswith('NOTE:')]
                if notes:
                    print(f'NOTE in prompt: {notes[-1]}', flush=True)
            except Exception as exc:                     # noqa: BLE001 — a dev tool
                print(f'could not read prompt: {exc}', file=sys.stderr, flush=True)

        reply = json.dumps({'command': ARGS.always, 'why': 'mock turn'})
        chunks = [
            {'choices': [{'delta': {'content': reply}}]},
            {'choices': [{'delta': {}, 'finish_reason': 'stop'}],
             'usage': {'prompt_tokens': 10, 'completion_tokens': 5}},
        ]
        self.send_response(200)
        self._cors()
        self.send_header('Content-Type', 'text/event-stream')
        self.send_header('Cache-Control', 'no-cache')
        self.end_headers()
        for chunk in chunks:
            self.wfile.write(f'data: {json.dumps(chunk)}\n\n'.encode())
            self.wfile.flush()
        self.wfile.write(b'data: [DONE]\n\n')
        self.wfile.flush()
        self.close_connection = True


def main():
    global ARGS
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--always', default='look', help='the command to answer every turn')
    parser.add_argument('--port', type=int, default=8412)
    parser.add_argument('--log-prompt', action='store_true', help='print NOTE lines seen in prompts')
    ARGS = parser.parse_args()
    print(f'mock model on http://127.0.0.1:{ARGS.port}/v1 — always "{ARGS.always}"', flush=True)
    ThreadingHTTPServer(('127.0.0.1', ARGS.port), Handler).serve_forever()


if __name__ == '__main__':
    main()
