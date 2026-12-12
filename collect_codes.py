"""Compare public redeem-code listings without changing the reviewed manifest."""

import argparse
import ast
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from http.client import HTTPException
from pathlib import Path
from urllib.request import urlopen

MANIFEST = Path(__file__).with_name('redeem-codes.json')
PRYDWEN = 'https://www.prydwen.gg/wuthering-waves/codes'
REPOSITORY = 'ok-oldking/ok-wuthering-waves'
LATEST = f'https://api.github.com/repos/{REPOSITORY}/releases/latest'
OK_WW = 'offline:redeem_codes.py'
CODE = re.compile(r'[A-Za-z0-9]{4,64}')
UTC_DATE = re.compile(r'(\d{1,2}) ([A-Z][a-z]{2}) (\d{4}), (\d{2}):(\d{2}) UTC')
MONTHS = 'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split()


def check_manifest(data):
    if (not isinstance(data, dict) or type(data.get('schema')) is not int
            or data['schema'] != 1 or not isinstance(data.get('codes'), list)):
        raise ValueError('Expected schema 1 and a codes list')
    known = set()
    for entry in data['codes']:
        required = {'code', 'regions', 'verified', 'expiresAt', 'sources'}
        if not isinstance(entry, dict) or not required.issubset(entry):
            raise ValueError('Incomplete manifest entry')
        code = entry['code']
        if not isinstance(code, str) or not CODE.fullmatch(code) or code.upper() in known:
            raise ValueError('Invalid or duplicate manifest code')
        known.add(code.upper())
        regions = entry['regions']
        if (not isinstance(regions, list) or any(r not in ('cn', 'global') for r in regions)
                or len(set(regions)) != len(regions) or type(entry['verified']) is not bool
                or (entry['verified'] and not regions)):
            raise ValueError(f'{code}: invalid regions or verification status')
        sources = entry['sources']
        if (not isinstance(sources, list) or not sources
                or any(not isinstance(s, str) or not s.strip() for s in sources)):
            raise ValueError(f'{code}: missing sources')
        expiry = entry['expiresAt']
        if expiry is not None and (not isinstance(expiry, str)
                                   or datetime.fromisoformat(expiry).tzinfo is None):
            raise ValueError(f'{code}: expected a timestamp with time zone or null')
    return known


class PageText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in ('head', 'script', 'style', 'noscript', 'template'):
            self.hidden += 1

    def handle_endtag(self, tag):
        if tag in ('head', 'script', 'style', 'noscript', 'template') and self.hidden:
            self.hidden -= 1

    def handle_data(self, data):
        if not self.hidden:
            self.parts.extend(data.split())


def parse_prydwen(text):
    page = PageText()
    page.feed(text)
    page.close()
    words = page.parts
    codes = {}
    for i in range(1, len(words)):
        code = words[i - 1]
        if words[i] != 'Active' or not CODE.fullmatch(code) or code.lower() in ('codes', 'code'):
            continue
        code = code.upper()
        # English UTC dates are independent of the machine's date locale.
        match = UTC_DATE.fullmatch(' '.join(words[i + 1:i + 6]))
        expiry = None
        if match:
            day, month, year, hour, minute = match.groups()
            expiry = datetime(int(year), MONTHS.index(month) + 1, int(day), int(hour),
                              int(minute), tzinfo=timezone.utc)
        if code in codes and codes[code] != expiry:
            raise ValueError(f'Prydwen: conflicting dates for {code}')
        codes[code] = expiry
    if not codes:
        raise ValueError('Prydwen: no CODE Active pairs found; check the page format')
    return codes


def parse_expiry(node):
    # Accept only the upstream datetime(..., tzinfo=timezone(timedelta(hours=...))) form.
    # Never import or execute the downloaded module.
    if isinstance(node, ast.Constant) and node.value is None:
        return None
    if (not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name)
            or node.func.id != 'datetime' or not 3 <= len(node.args) <= 6
            or len(node.keywords) != 1 or node.keywords[0].arg != 'tzinfo'):
        raise ValueError('ok-ww: unsupported EXPIRE_AT')
    zone = node.keywords[0].value
    if (not isinstance(zone, ast.Call) or not isinstance(zone.func, ast.Name)
            or zone.func.id != 'timezone' or len(zone.args) != 1 or zone.keywords):
        raise ValueError('ok-ww: unsupported timezone')
    delta = zone.args[0]
    if (not isinstance(delta, ast.Call) or not isinstance(delta.func, ast.Name)
            or delta.func.id != 'timedelta' or delta.args or len(delta.keywords) != 1
            or delta.keywords[0].arg != 'hours'):
        raise ValueError('ok-ww: unsupported UTC offset')
    fields = [ast.literal_eval(arg) for arg in node.args]
    hours = ast.literal_eval(delta.keywords[0].value)
    if any(type(value) is not int for value in [*fields, hours]):
        raise ValueError('ok-ww: expected integer date components')
    return datetime(*fields, tzinfo=timezone(timedelta(hours=hours)))


def parse_ok_ww(text):
    values = {}
    for stmt in ast.parse(text).body:
        if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1:
            target = stmt.targets[0]
        elif isinstance(stmt, ast.AnnAssign) and stmt.value is not None:
            target = stmt.target
        else:
            continue
        if isinstance(target, ast.Name) and target.id in ('CODES', 'EXPIRE_AT'):
            if target.id in values:
                raise ValueError(f'ok-ww: repeated {target.id}')
            values[target.id] = stmt.value
    if values.keys() != {'CODES', 'EXPIRE_AT'}:
        raise ValueError('ok-ww: expected top-level CODES and EXPIRE_AT')
    codes = ast.literal_eval(values['CODES'])
    if (not isinstance(codes, (list, tuple)) or not codes
            or any(not isinstance(code, str) or not CODE.fullmatch(code) for code in codes)):
        raise ValueError('ok-ww: expected a nonempty list of literal codes')
    return dict.fromkeys((code.upper() for code in codes), parse_expiry(values['EXPIRE_AT']))


def release_candidates(prydwen, known):
    release = json.loads(read_source(LATEST, None, 1024 * 1024))
    if not isinstance(release, dict):
        raise ValueError('ok-ww: invalid release metadata')
    tag = release.get('tag_name')
    if (release.get('draft') is not False or release.get('prerelease') is not False
            or not release.get('published_at') or not isinstance(tag, str)
            or not re.fullmatch(r'v[0-9]+\.[0-9]+\.[0-9]+', tag)):
        raise ValueError('ok-ww: expected a published stable release')
    path = f'{tag}/src/task/redeem_codes.py'
    module = read_source(f'https://raw.githubusercontent.com/{REPOSITORY}/{path}', None, 128 * 1024)
    codes = parse_ok_ww(module)
    report = candidates(prydwen, codes, known, source=f'https://github.com/{REPOSITORY}/blob/{path}')
    expiry = next(iter(codes.values()))
    if expiry is None or expiry <= datetime.now(timezone.utc):
        return report
    # Match the published all-server statement immediately above CODES, including its deadline.
    local = expiry.astimezone(timezone(timedelta(hours=8)))
    statement = f'They expire {local:%Y-%m-%d %H:%M} UTC+8 on every server.'
    lines = module.splitlines()
    if not local.second and any(line.startswith('# ') and line.endswith('. ' + statement)
                                and following.startswith('CODES = ') for line, following in zip(lines, lines[1:])):
        for row in report['candidates']:
            if row['code'] in codes and 'expiryConflict' not in row:
                row.update(verified=True, regions=['cn', 'global'])
    return report


def candidates(prydwen, ok_ww, known, *, source=OK_WW):
    rows = []
    for code in sorted(prydwen.keys() | ok_ww.keys()):
        found = {url: listing[code] for url, listing in ((PRYDWEN, prydwen), (source, ok_ww))
                 if code in listing}
        dates = {url: dt for url, dt in found.items() if dt is not None}
        row = {'code': code, 'isNew': code not in known, 'regions': [], 'verified': False,
               'sources': list(found)}
        if len(set(dates.values())) > 1:
            row['expiryConflict'] = {url: dt.isoformat() for url, dt in dates.items()}
        elif dates:
            row['expiresAt'] = (dates.get(source) or dates[PRYDWEN]).isoformat()
        rows.append(row)
    return {'candidates': rows}


def read_source(url, path, limit):
    with (path.open('rb') if path else urlopen(url, timeout=15)) as stream:
        payload = stream.read(limit + 1)
    if len(payload) > limit:
        raise ValueError(f'{url}: source exceeds {limit} bytes')
    return payload.decode('utf-8-sig')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check', action='store_true', help='validate the local manifest only')
    mode.add_argument('--fetch', action='store_true', help='download both public sources')
    mode.add_argument('--release', action='store_true', help='check only the latest stable ok-ww release')
    mode.add_argument('--offline', nargs=2, type=Path, metavar=('PRYDWEN', 'OK_WW'),
                      help='read a page or copied text and an upstream Python file')
    args = parser.parse_args(argv)
    try:
        known = check_manifest(json.loads(MANIFEST.read_text(encoding='utf-8-sig')))
        if args.check:
            print(json.dumps({'valid': True, 'count': len(known)}))
            return 0
        if args.offline:
            page, module = args.offline
            prydwen = parse_prydwen(read_source(PRYDWEN, page, 4 * 1024 * 1024))
            ok_ww = parse_ok_ww(read_source(OK_WW, module, 128 * 1024))
            report = candidates(prydwen, ok_ww, known)
        else:
            prydwen = {} if args.release else parse_prydwen(read_source(PRYDWEN, None, 4 * 1024 * 1024))
            report = release_candidates(prydwen, known)
        print(json.dumps(report, indent=2))
        return 0
    except (OSError, HTTPException, ValueError, SyntaxError, RecursionError, OverflowError) as exc:
        print(f'Collection failed: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
