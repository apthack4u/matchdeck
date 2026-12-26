"""Build the static fixture file. A failed refresh must not replace good data."""
import argparse
import hashlib
import json
from pathlib import Path
import tempfile
import time
from urllib.request import build_opener, HTTPRedirectHandler, Request

from live_parser import parse_fixtures

SOURCES = ('https://soccerbox.st/football-streams', 'https://soccerbox.st/epl-streams')
INTERVAL = 900
MAX_BYTES = 5 * 1024 * 1024


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def read_html(stream):
    data = stream.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError('Schedule too large')
    return data.decode('utf-8')


def fetch(source):
    if source not in SOURCES:
        raise ValueError('Unknown schedule')
    request = Request(source, headers={'User-Agent': 'Matchdeck/1.0 (football schedule)',
                                       'Accept': 'text/html', 'Accept-Encoding': 'identity'})
    with build_opener(NoRedirect()).open(request, timeout=20) as response:
        if response.status != 200 or response.headers.get_content_type() != 'text/html':
            raise ValueError('Expected a public HTML schedule')
        return read_html(response)


def collect(offline=None):
    merged, feeds = {}, []
    for index, source in enumerate(SOURCES):
        if offline:
            path = offline[index]
            with path.open('rb') as stream:
                html = read_html(stream)
            checked = int(path.stat().st_mtime)
        else:
            if index:
                time.sleep(3.2)
            html = fetch(source)
            checked = int(time.time())
        rows = parse_fixtures(html)
        if not rows:
            raise ValueError('No valid fixtures at ' + source)
        feeds.append(dict(checked=checked, error=None))
        for row in rows:
            identity = (row['url'] + '|' + row['utc']).encode()
            merged[row['url']] = dict(row, id=hashlib.sha256(identity).hexdigest()[:20])
    now = max(feed['checked'] for feed in feeds)
    return dict(matches=sorted(merged.values(), key=lambda row: row['utc']),
                feeds=feeds, refreshing=False, serverTime=now, interval=INTERVAL, next=now + INTERVAL)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, default=Path('_site/data.json'))
    parser.add_argument('--offline', type=Path, nargs=2, metavar=('FOOTBALL_HTML', 'EPL_HTML'))
    args = parser.parse_args()
    try:
        data = collect(args.offline)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=args.out.parent) as directory:
            tmp = Path(directory) / 'data.json'
            tmp.write_text(json.dumps(data, ensure_ascii=False, separators=(',', ':')) + '\n', encoding='utf-8')
            tmp.replace(args.out)
        print(f"Published data prepared for {len(data['matches'])} fixtures.")
    except Exception as exc:
        parser.exit(1, f"Fixture update failed ({type(exc).__name__}): {exc}\n")


if __name__ == '__main__':
    main()
