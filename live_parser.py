"""Parse fixture names and kickoff times from public SoccerBox schedules."""
import re
from datetime import datetime, timezone
from html.parser import HTMLParser


class FixtureParser(HTMLParser):
    fixture = re.compile(r"(?:https://soccerbox\.st)?(/[a-z0-9][a-z0-9-]*/[a-z0-9][a-z0-9-]*-stream)/?")
    timestamp = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}(?::[0-9]{2})?(?:Z|[+-][0-9]{2}:[0-5][0-9])")

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows = {}
        self.skipped = []
        self.depth = 0
        self.summary = self.heading = False

    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style', 'noscript', 'template', 'textarea', 'iframe'):
            self.skipped.append(tag)
            return
        if self.skipped:
            return
        if tag == 'details':
            self.depth += 1
        elif self.depth == 1 and tag == 'summary':
            self.summary, self.heading = True, False
            self.names = []
            self.url = self.start = None
        elif self.depth == 1 and self.summary:
            attrs = dict(attrs)
            if tag == 'a' and not self.url:
                match = self.fixture.fullmatch(attrs.get('href') or '')
                if match:
                    self.url = 'https://soccerbox.st' + match[1]
            elif tag == 'time' and not self.start:
                self.start = attrs.get('content') or attrs.get('datetime')
            elif tag == 'h2':
                self.heading = True

    def handle_data(self, data):
        if not self.skipped and self.depth == 1 and self.summary and self.heading:
            self.names.append(data)

    def handle_endtag(self, tag):
        if self.skipped:
            if self.skipped[-1] == tag:
                self.skipped.pop()
        elif tag == 'details':
            self.depth = max(0, self.depth - 1)
            if not self.depth:
                self.summary = False
        elif self.depth == 1 and self.summary:
            if tag == 'h2':
                self.heading = False
            elif tag == 'summary':
                self.summary = False
                self.add_fixture()

    def add_fixture(self):
        if not self.url or not self.timestamp.fullmatch(self.start or ''):
            return
        teams = re.split(r'\s+vs\.?\s+', ' '.join(''.join(self.names).split()), flags=re.I)
        if len(teams) != 2 or any(not t or len(t) > 90 or re.search(r'[<>\x00-\x1f]', t) for t in teams):
            return
        try:
            kickoff = datetime.fromisoformat(self.start.replace('Z', '+00:00')).astimezone(timezone.utc)
        except (ValueError, OverflowError):
            return
        utc = kickoff.isoformat(timespec='seconds').replace('+00:00', 'Z')
        self.rows[self.url] = dict(home=teams[0], away=teams[1], utc=utc, url=self.url)


def parse_fixtures(html):
    parser = FixtureParser()
    parser.feed(html)
    parser.close()
    return sorted(parser.rows.values(), key=lambda row: row['utc'])
