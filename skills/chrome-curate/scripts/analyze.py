#!/usr/bin/env python3
"""Chromeから取得済みの資料を分析する。ブラウザの状態は変更しない。"""
import argparse
import collections
import datetime as dt
import hashlib
import html
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import shutil
import sqlite3
import sys
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit
from zoneinfo import ZoneInfo

PAGE_ID = re.compile(r'([a-f0-9]{32}|[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12})/?$', re.I)
TRACKING = {'source', 'pvs', '__dm_a'}
PR = re.compile(r'^https?://(?:www\.)?github\.com/[^/]+/[^/]+/pull/\d+(?:[/?#]|$)', re.I)


def load(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def notion_host(host):
    host = (host or '').lower()
    return host in {'notion.so', 'www.notion.so', 'app.notion.com', 'notion.com', 'www.notion.com'} or host.endswith('.notion.site')


def identity(url):
    """実際のURLを保持し、同一機能の比較と訪問集計のキーを分ける。"""
    if not isinstance(url, str) or not url:
        raise ValueError('URL must be a nonempty string')
    p = urlsplit(url)
    target = p
    login = notion_host(p.hostname) and p.path.rstrip('/') == '/login'
    if login:
        values = dict(parse_qsl(p.query)).get('redirectURL')
        if values:
            proposed = urlsplit(urljoin('https://' + p.netloc, values))
            if notion_host(proposed.hostname):
                target = proposed
    match = PAGE_ID.search(target.path) if notion_host(target.hostname) else None
    if match:
        page_id = match.group(1).replace('-', '').lower()
        params = [(k, v) for k, v in parse_qsl(target.query, keep_blank_values=True) if k not in TRACKING]
        target_key = urlunsplit(('https', 'notion.page', '/' + page_id, urlencode(params), target.fragment))
        exact = urlunsplit((p.scheme.lower(), p.netloc.lower(), p.path or '/', p.query, p.fragment)) if login else target_key
        group = 'notion:' + page_id
    else:
        page_id = None
        exact = urlunsplit((p.scheme.lower(), p.netloc.lower(), p.path or '/', p.query, p.fragment))
        target_key = exact
        group = exact
    return {'url': url, 'exact_key': exact, 'target_key': target_key, 'visit_group_key': group,
            'notion_page_id': page_id, 'is_login': login, 'individual_pr': bool(PR.match(url))}


def canonical_node(n):
    if not isinstance(n, dict):
        raise ValueError('Bookmark node must be an object')
    title = n.get('title', n.get('name'))
    if not isinstance(title, str):
        raise ValueError('Bookmark node title is missing')
    if 'url' in n:
        identity(n['url'])
        return {'title': title, 'url': n['url']}
    if not isinstance(n.get('children'), list):
        raise ValueError('Folder children are missing; fetch a complete tree')
    result = {'title': title, 'children': [canonical_node(c) for c in n['children']]}
    if n.get('folderType') == 'bookmarks-bar' or n.get('toolbar'):
        result['toolbar'] = True
    return result


def forest(data):
    if isinstance(data, dict) and 'roots' in data:
        result = []
        for key in ('bookmark_bar', 'other', 'synced'):
            n = data['roots'].get(key)
            if n is not None:
                item = canonical_node(n)
                if key == 'bookmark_bar':
                    item['toolbar'] = True
                result.append(item)
        return result
    if isinstance(data, dict) and 'tree' in data:
        return forest(data['tree'])
    if isinstance(data, dict) and data.get('id') == '0':
        return [canonical_node(n) for n in data.get('children', [])]
    if isinstance(data, list):
        if len(data) == 1 and data[0].get('id') == '0':
            return forest(data[0])
        return [canonical_node(n) for n in data]
    raise ValueError('Expected Chrome roots or a complete extension bookmark tree')


def links(nodes, path=()):
    result = []
    for n in nodes:
        if 'url' in n:
            result.append({'title': n['title'], 'url': n['url'], 'path': list(path)})
        else:
            result.extend(links(n['children'], path + (n['title'],)))
    return result


def link_input(data):
    if isinstance(data, dict):
        for k in ('entries', 'bookmarks'):
            if isinstance(data.get(k), list):
                return link_input(data[k])
    if isinstance(data, list) and all(isinstance(x, str) for x in data):
        return [{'url': x, 'title': x} for x in data]
    if isinstance(data, list) and all(isinstance(x, dict) and 'url' in x for x in data):
        return [{'url': x['url'], 'title': x.get('title', x.get('name', x['url']))} for x in data]
    return links(forest(data))


def outdir(value, inputs=()):
    p = Path(value).expanduser().resolve()
    lower = str(p).lower().replace('\\', '/')
    if any(x in lower for x in ('/google/chrome', '/google-chrome', '/chromium/', '/microsoft/edge')):
        raise ValueError('Output must be outside browser storage')
    if any(p == Path(x).expanduser().resolve() for x in inputs):
        raise ValueError('Output must not replace an input')
    p.mkdir(parents=True, exist_ok=False)
    return p


def save(folder, name, value):
    (folder / name).write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def html_export(nodes):
    def emit(n, level=1):
        pad = '    ' * level
        title = html.escape(n['title'])
        if 'url' in n:
            return pad + '<DT><A HREF="' + html.escape(n['url'], quote=True) + '">' + title + '</A>\n'
        flag = ' PERSONAL_TOOLBAR_FOLDER="true"' if n.get('toolbar') else ''
        return pad + '<DT><H3' + flag + '>' + title + '</H3>\n' + pad + '<DL><p>\n' + ''.join(emit(c, level + 1) for c in n['children']) + pad + '</DL><p>\n'
    return '<!DOCTYPE NETSCAPE-Bookmark-file-1>\n<META HTTP-EQUIV="Content-Type" CONTENT="text/html; charset=UTF-8">\n<TITLE>Bookmarks</TITLE><H1>Bookmarks</H1>\n<DL><p>\n' + ''.join(emit(n) for n in nodes) + '</DL><p>\n'


class BookmarkParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = {'children': []}
        self.stack = [self.root]
        self.pending = None
        self.tag = None
        self.text = ''
        self.attrs = {}

    def handle_starttag(self, tag, attrs):
        if tag in ('h3', 'a'):
            self.tag, self.text, self.attrs = tag, '', dict(attrs)
        if tag == 'dl' and self.pending is not None:
            self.stack.append(self.pending)
            self.pending = None

    def handle_data(self, data):
        if self.tag:
            self.text += data

    def handle_endtag(self, tag):
        if tag == 'h3' and self.tag == 'h3':
            n = {'title': self.text, 'children': []}
            if self.attrs.get('personal_toolbar_folder') == 'true':
                n['toolbar'] = True
            self.stack[-1]['children'].append(n)
            self.pending, self.tag = n, None
        elif tag == 'a' and self.tag == 'a':
            self.stack[-1]['children'].append({'title': self.text, 'url': self.attrs['href']})
            self.tag = None
        elif tag == 'dl' and len(self.stack) > 1:
            self.stack.pop()


def parsed_html(text):
    p = BookmarkParser()
    p.feed(text)
    return p.root['children']


def summarize(nodes):
    rows = links(nodes)
    grouped = collections.defaultdict(list)
    for i, r in enumerate(rows):
        grouped[identity(r['url'])['exact_key']].append(i)
    empty = []
    def walk(ns, path=()):
        for n in ns:
            if 'children' in n:
                here = path + (n['title'],)
                if not n['children']:
                    empty.append(list(here))
                walk(n['children'], here)
    walk(nodes)
    return {'count': len(rows), 'duplicate_groups': [v for v in grouped.values() if len(v) > 1],
            'empty_folders': empty, 'empty_folders_include_system_roots': True, 'individual_prs': [r for r in rows if PR.match(r['url'])]}


def export_bookmarks(args):
    data = load(args.input)
    nodes = forest(data)
    if not links(nodes):
        raise ValueError('Empty bookmark input; verify collection before exporting')
    text = html_export(nodes)
    if parsed_html(text) != nodes:
        raise ValueError('HTML round trip changed the bookmark tree')
    folder = outdir(args.output_dir, [args.input])
    shutil.copyfile(args.input, folder / 'source.json')
    (folder / 'bookmarks.html').write_text(text, encoding='utf-8')
    result = dict(summarize(nodes), html_roundtrip_equal=True, source_sha256=hashlib.sha256(Path(args.input).read_bytes()).hexdigest())
    save(folder, 'verification.json', result)
    return result


def compare_bookmarks(args):
    before, after = forest(load(args.before)), forest(load(args.after))
    b, a = links(before), links(after)
    bc, ac = collections.Counter(r['url'] for r in b), collections.Counter(r['url'] for r in a)
    return {'structure_equal': before == after, 'before_count': len(b), 'after_count': len(a),
            'removed_urls': list((bc - ac).elements()), 'added_urls': list((ac - bc).elements()),
            'before': summarize(before), 'after': summarize(after),
            'note': 'Differences require review; this command does not approve or apply them.'}


def parse_time(value):
    result = dt.datetime.fromisoformat(value.replace('Z', '+00:00'))
    if result.tzinfo is None:
        raise ValueError('Timestamp must include a UTC offset')
    return result.astimezone(dt.timezone.utc)


def history(args):
    requested = link_input(load(args.urls))
    if not requested:
        raise ValueError('Empty URL input; no usage conclusion can be drawn')
    as_of, tz = parse_time(args.as_of), ZoneInfo(args.timezone)
    folder = outdir(args.output_dir, [args.input, args.urls])
    copied = folder / 'history.sqlite'
    shutil.copyfile(args.input, copied)
    con = sqlite3.connect(copied.as_uri() + '?mode=ro&immutable=1', uri=True)
    try:
        if con.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
            raise ValueError('History snapshot failed SQLite integrity check')
        epoch = dt.datetime(1601, 1, 1, tzinfo=dt.timezone.utc)
        hi = (as_of - epoch).total_seconds() * 1e6
        visits = collections.defaultdict(list)
        for url, stamp in con.execute('SELECT urls.url, visits.visit_time FROM visits JOIN urls ON urls.id=visits.url WHERE visits.visit_time<=?', (hi,)):
            visits[identity(url)['visit_group_key']].append(epoch + dt.timedelta(microseconds=stamp))
    finally:
        con.close()
    rows = []
    for r in requested:
        ident = identity(r['url'])
        stamps = visits[ident['visit_group_key']]
        row = dict(r, visit_group_key=ident['visit_group_key'], last_visit=max(stamps).isoformat() if stamps else None)
        for days in (30, 90):
            recent = [t for t in stamps if t >= as_of - dt.timedelta(days=days)]
            row['visits_' + str(days)] = len(recent)
            row['days_' + str(days)] = len({t.astimezone(tz).date() for t in recent})
        rows.append(row)
    result = {'as_of': as_of.isoformat(), 'timezone': args.timezone, 'window': 'rolling 30/90 days ending at as_of',
              'source_sha256': hashlib.sha256(copied.read_bytes()).hexdigest(), 'wal_included': False,
              'wal_present_at_source': Path(str(args.input) + '-wal').exists(),
              'limitation': 'Single-file snapshot excludes WAL and may omit recent visits. Counts are raw visit records, not human clicks. Zero is not a removal recommendation.',
              'entries': rows}
    save(folder, 'usage.json', result)
    return {'entries': len(rows), 'as_of': result['as_of'], 'wal_included': False, 'output': str(folder / 'usage.json')}


def tab_snapshot(data):
    if not isinstance(data, dict) or not isinstance(data.get('tabs'), list) or not data['tabs']:
        raise ValueError('Expected a nonempty tabs snapshot; empty collection is unverified')
    ids = []
    for t in data['tabs']:
        if not all(k in t for k in ('id', 'url', 'windowId', 'index', 'groupId', 'pinned')):
            raise ValueError('Tab snapshot requires id/url/windowId/index/groupId/pinned')
        ids.append(str(t['id']))
    if len(ids) != len(set(ids)):
        raise ValueError('Duplicate tab IDs')
    return data


def analyze_tabs(args):
    data = tab_snapshot(load(args.input))
    bookmarks = link_input(load(args.bookmarks)) if args.bookmarks else []
    if args.bookmarks and not bookmarks:
        raise ValueError('Empty bookmark collection is unverified')
    matches = collections.defaultdict(list)
    for b in bookmarks:
        matches[identity(b['url'])['target_key']].append(b)
    groups = collections.defaultdict(list)
    for t in data['tabs']:
        groups[identity(t['url'])['exact_key']].append(t['id'])
    rows = []
    for t in data['tabs']:
        ident = identity(t['url'])
        protected = [k for k in ('active', 'audible') if t.get(k)]
        if t.get('status') != 'complete':
            protected.append('loading_or_status_unknown')
        # 明示した現在の確認結果だけを使い、欠落を安全と解釈しない。
        check = t.get('safety', {})
        if not isinstance(check, dict):
            raise ValueError('Tab safety must be an object when provided')
        for flag in ('unsaved', 'editing', 'running', 'other_agent'):
            if check.get(flag) is True:
                protected.append(flag)
        if check.get('checked') is not True or any(check.get(k) is not False for k in ('unsaved', 'editing', 'running', 'other_agent')):
            protected.append('safety_unverified')
        rows.append(dict(t, bookmark_matches=matches[ident['target_key']], exact_duplicate_ids=groups[ident['exact_key']] if len(groups[ident['exact_key']]) > 1 else [],
                         individual_pr=ident['individual_pr'], protection_reasons=protected,
                         decision='retain_for_review' if protected else 'review_eligible_not_authorized'))
    folder = outdir(args.output_dir, [args.input] + ([args.bookmarks] if args.bookmarks else []))
    shutil.copyfile(args.input, folder / 'source.json')
    save(folder, 'analysis.json', {'tabs': rows, 'groups': data.get('groups', []), 'note': 'Pinned status, duplicates, bookmarks and PR links never authorize closure. Refresh state and obtain required action-time confirmation.'})
    body = ''.join('<li><a href="' + html.escape(t['url'], quote=True) + '">' + html.escape(t.get('title', t['url'])) + '</a></li>' for t in data['tabs'] if urlsplit(t['url']).scheme in ('http', 'https', 'about'))
    (folder / 'restore.html').write_text('<!doctype html><meta charset="utf-8"><title>Tab recovery</title><p>URLs only. Use source.json for window/group/pin/order. Unsaved input and application memory are not restored.</p><ol>' + body + '</ol>', encoding='utf-8')
    return {'count': len(rows), 'protected': sum(bool(r['protection_reasons']) for r in rows), 'closed': 0, 'output': str(folder)}


def compare_tabs(args):
    before, after = tab_snapshot(load(args.before)), tab_snapshot(load(args.after))
    b, a = {str(t['id']): t for t in before['tabs']}, {str(t['id']): t for t in after['tabs']}
    removed, added = set(b) - set(a), set(a) - set(b)
    allowed = set(args.closed_id or [])
    result = {'before_count': len(b), 'after_count': len(a), 'removed_ids': sorted(removed), 'added_ids': sorted(added),
              'unrequested_removed_ids': sorted(removed - allowed), 'requested_still_present': sorted(allowed & set(a)),
              'preserved_layout_changed': [i for i in b.keys() & a.keys() if any(b[i].get(k) != a[i].get(k) for k in ('windowId', 'groupId', 'pinned'))]}
    result['requested_not_in_before'] = sorted(allowed - set(b))
    windows = {t['windowId'] for t in before['tabs']}
    result['preserved_order_changed_windows'] = [w for w in windows if [str(t['id']) for t in sorted(before['tabs'], key=lambda t: t['index']) if t['windowId'] == w and str(t['id']) in a] != [str(t['id']) for t in sorted(after['tabs'], key=lambda t: t['index']) if t['windowId'] == w and str(t['id']) in b]]
    result['preserved_urls_changed'] = [i for i in b.keys() & a.keys() if b[i]['url'] != a[i]['url']]
    result['preserved_titles_changed'] = [i for i in b.keys() & a.keys() if b[i].get('title') != a[i].get('title')]
    result['passes'] = not result['requested_not_in_before'] and not result['preserved_urls_changed'] and not result['preserved_titles_changed'] and not result['preserved_order_changed_windows'] and not result['unrequested_removed_ids'] and not result['requested_still_present'] and not result['preserved_layout_changed']
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    p = sub.add_parser('normalize'); p.add_argument('urls', nargs='+')
    p = sub.add_parser('export-bookmarks'); p.add_argument('--input', required=True); p.add_argument('--output-dir', required=True)
    p = sub.add_parser('compare-bookmarks'); p.add_argument('--before', required=True); p.add_argument('--after', required=True)
    p = sub.add_parser('history'); p.add_argument('--input', required=True); p.add_argument('--urls', required=True); p.add_argument('--as-of', required=True); p.add_argument('--timezone', required=True); p.add_argument('--output-dir', required=True)
    p = sub.add_parser('tabs'); p.add_argument('--input', required=True); p.add_argument('--bookmarks'); p.add_argument('--output-dir', required=True)
    p = sub.add_parser('compare-tabs'); p.add_argument('--before', required=True); p.add_argument('--after', required=True); p.add_argument('--closed-id', action='append')
    args = parser.parse_args()
    try:
        funcs = {'normalize': lambda x: [identity(u) for u in x.urls], 'export-bookmarks': export_bookmarks,
                 'compare-bookmarks': compare_bookmarks, 'history': history, 'tabs': analyze_tabs, 'compare-tabs': compare_tabs}
        result = funcs[args.command](args)
        print(json.dumps({'status': 'ok', 'result': result}, ensure_ascii=False))
        if isinstance(result, dict) and result.get('passes') is False:
            return 1
        return 0
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as exc:
        print(json.dumps({'status': 'failed', 'error_class': type(exc).__name__, 'reason': str(exc)}, ensure_ascii=False))
        return 2


if __name__ == '__main__':
    sys.exit(main())
