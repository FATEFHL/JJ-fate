"""Read a public repository's rendered README directly, without the REST API."""
from html.parser import HTMLParser
import json
import re
import time
import urllib.error
import os
import urllib.request
from urllib.parse import urlsplit

CACHE = {}


class Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style'):
            self.skip += 1
        if not self.skip and tag in ('p', 'div', 'h1', 'h2', 'h3', 'h4', 'li', 'br', 'tr', 'pre'):
            self.parts.append('\n')

    def handle_endtag(self, tag):
        if tag in ('script', 'style') and self.skip:
            self.skip -= 1
        if not self.skip and tag in ('p', 'div', 'li', 'pre'):
            self.parts.append('\n')

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


class Embedded(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.active = False
        self.buf = []
        self.payloads = []

    def handle_starttag(self, tag, attrs):
        if tag == 'script' and dict(attrs).get('type') == 'application/json':
            self.active = True
            self.buf = []

    def handle_data(self, data):
        if self.active:
            self.buf.append(data)

    def handle_endtag(self, tag):
        if tag == 'script' and self.active:
            self.active = False
            try:
                self.payloads.append(json.loads(''.join(self.buf)))
            except ValueError:
                pass


def find_readme(value):
    if isinstance(value, dict):
        if value.get('preferredFileType') == 'readme' and isinstance(value.get('richText'), str):
            parser = Text()
            parser.feed(value['richText'])
            body = re.sub(r'\n[ \t]*\n+', '\n\n', ''.join(parser.parts)).strip()
            if body:
                return body, str(value.get('path') or 'README')
        for child in value.values():
            found = find_readme(child)
            if found:
                return found
    elif isinstance(value, list):
        for child in value:
            found = find_readme(child)
            if found:
                return found
    return None


def repository_url(target):
    target = target.strip().strip('“”‘’\'"「」『』《》〈〉【】[]（）()<>').rstrip('。，,；;！!？?')
    if '://' not in target:
        target = 'https://github.com/' + target
    try:
        parsed = urlsplit(target)
        if parsed.scheme != 'https' or parsed.hostname != 'github.com' or parsed.username or parsed.password or parsed.port not in (None, 443):
            return None
        match = re.fullmatch(r'/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/?', parsed.path)
        if not match or match[1] in ('.', '..') or match[2] in ('.', '..'):
            return None
        name = match[1] + '/' + re.sub(r'\.git$', '', match[2])
        return 'https://github.com/' + name, name
    except ValueError:
        return None


class Redirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not repository_url(newurl):
            raise ValueError('Unexpected repository redirect')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def read_repository(target, deadline):
    repository = repository_url(target)
    if not repository:
        return None  # Issue/PR actions retain their existing dedicated reader.
    url, name = repository
    cached = CACHE.get(url)
    if cached and time.monotonic() - cached[0] < 300:
        return cached[1]
    handlers = [Redirects()]
    proxy = os.environ.get('OUTBOUND_PROXY', '').strip()
    if proxy:
        handlers.append(urllib.request.ProxyHandler({'http': proxy, 'https': proxy}))
    opener = urllib.request.build_opener(*handlers)
    try:
        request = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0', 'Accept': 'text/html'})
        with opener.open(request, timeout=max(.1, min(20, deadline-time.monotonic()))) as response:
            raw = response.read(3_000_001)
        if len(raw) > 3_000_000:
            raise ValueError('Repository page exceeds limit')
        parser = Embedded()
        parser.feed(raw.decode('utf-8', errors='replace'))
        found = next((result for payload in parser.payloads if (result := find_readme(payload))), None)
        if not found:
            return {'ok': False, 'error': {'code': 'README_UNAVAILABLE'}}
        body, path = found
        result = {'ok': True, 'backend': 'github-public-page', 'items': [
            {'title': name + ' · ' + path, 'url': url, 'text': body[:40000], 'evidence_kind': '实际读取的仓库README（公开网页）'}]}
        if len(CACHE) >= 32:
            CACHE.pop(next(iter(CACHE)))
        CACHE[url] = (time.monotonic(), result)
        return result
    except urllib.error.HTTPError as exc:
        code = {404: 'NOT_FOUND', 429: 'RATE_LIMITED', 403: 'PLATFORM_BLOCKED', 401: 'NEED_LOGIN'}.get(exc.code, 'UPSTREAM_BROKEN')
        return {'ok': False, 'error': {'code': code}}
    except (OSError, ValueError):
        return {'ok': False, 'error': {'code': 'UPSTREAM_BROKEN'}}
