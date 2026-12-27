"""Build the static fixture file. A failed refresh must not replace good data."""
import argparse
import re
from urllib.error import HTTPError
from http.client import HTTPException
from datetime import datetime
import hashlib
import json
from pathlib import Path
import tempfile
import time
from urllib.request import build_opener, HTTPRedirectHandler, Request

from live_parser import parse_fixtures, parse_embed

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


def fetch(source, match=False):
    if source not in SOURCES and not (match and MATCH.fullmatch(source)):
        raise ValueError('Unknown schedule')
    request = Request(source, headers={'User-Agent': 'Matchdeck/1.0 (football schedule)',
                                       'Accept': 'text/html', 'Accept-Encoding': 'identity'})
    with build_opener(NoRedirect()).open(request, timeout=12 if match else 20) as response:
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


# Optional share links. Cache a confirmed link only for the corresponding
# fixture. Do not copy any scripts, video URLs, referrers or session data.
PUBLISHED = 'https://apthack4u.github.io/matchdeck/data.json'
EMBED = re.compile(r'https://sportsframe\.me/football/[a-z0-9-]+-stream-[1-9][0-9]*')
MATCH = re.compile(r'https://soccerbox\.st/[a-z0-9][a-z0-9-]*/[a-z0-9][a-z0-9-]*-stream')
BATCH = 14
DELAY = 3.25


def previous_matches():
    rows = {}
    for location in ('bundled', 'deployed'):
        try:
            if location == 'deployed':
                req = Request(PUBLISHED, headers={'Accept': 'application/json'})
                with build_opener(NoRedirect()).open(req, timeout=7) as reply:
                    payload = read_html(reply)
            else:
                payload = Path(__file__).with_name('data.json').read_text(encoding='utf-8')
            for old in json.loads(payload)['matches']:
                if not isinstance(old, dict) or not isinstance(old.get('id'), str):
                    continue
                stamp = old.get('embedChecked', 0)
                if isinstance(stamp, int) and 0 < stamp <= time.time()+60:
                    if stamp >= rows.get(old['id'], {}).get('embedChecked', 0):
                        rows[old['id']] = old
        except (OSError, ValueError, KeyError, TypeError, HTTPException):
            # A newly published project may not have a previous build.
            continue
    return rows


def add_embeds(data):
    now = int(time.time())
    cache = previous_matches()
    queue = []
    for row in data['matches']:
        if not MATCH.fullmatch(row['url']):
            continue
        old = cache.get(row['id'], {})
        checked = 0
        if old.get('url') == row['url'] and old.get('utc') == row['utc']:
            checked = old['embedChecked']
            row['embedChecked'] = checked
            link = old.get('embed')
            if isinstance(link, str) and EMBED.fullmatch(link):
                row['embed'] = link
        kickoff = int(datetime.fromisoformat(row['utc'].replace('Z','+00:00')).timestamp())
        until = kickoff-now
        if until < -4*3600:
            row.pop('embed',None)
            continue
        near = -3*3600 <= until <= 90*60
        # Check near-kickoff pages first, including fixtures without an
        # embed before kickoff. Rotate through the rest on later builds.
        wait = (3000 if 'embed' in row else 750) if near else (86400 if 'embed' in row else 21600)
        if now-checked < wait and not (near and checked < kickoff-90*60):
            continue
        priority = 0 if near and not row.get('embed') else 1 if near else 2
        queue.append(((priority,checked,abs(until),row['id']),row))
    deadline = time.monotonic()+96
    requests = 0
    for _, row in sorted(queue, key=lambda x:x[0])[:BATCH]:
        if time.monotonic()+17 > deadline:
            break
        time.sleep(DELAY)
        requests += 1
        try:
            markup = fetch(row['url'],match=True)
            link = parse_embed(markup)
            row['embedChecked'] = int(time.time())
            if link and EMBED.fullmatch(link):
                row['embed'] = link
            else:
                row.pop('embed',None)
        except HTTPError as error:
            if error.code in (401,403,429,503):
                break
        except (OSError, ValueError, HTTPException):
            # Do not let a temporary match page failure take down the schedule.
            continue
    print('Public share links:',sum('embed' in row for row in data['matches']),
          'match pages checked:',requests,flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, default=Path('_site/data.json'))
    parser.add_argument('--offline', type=Path, nargs=2, metavar=('FOOTBALL_HTML', 'EPL_HTML'))
    args = parser.parse_args()
    try:
        data = collect(args.offline)
        if not args.offline:
            add_embeds(data)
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
