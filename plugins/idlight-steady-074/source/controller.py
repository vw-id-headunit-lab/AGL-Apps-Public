# -*- coding: utf-8 -*-
"""Bounded IO for the single light display, model 2995."""
from __future__ import absolute_import, unicode_literals, print_function

import os
import re
import signal
import time

import bounded
import compat
PURPOSE_URI = '/smartlight/purposes/ed908b2c-4d20-5b22-8609-0389ca7047f6'
BASE = 'http://[fd53:7cb8:383:3::73]:49520/smartlight/'
QUEUE_PATH = 'queuedpurposes/'
PLAYERS_PATH = 'players/'
MAX_BODY = 131072


_ID_RE = re.compile(r'^[A-Za-z0-9_-][A-Za-z0-9_.-]{0,63}\Z')
_UUID = re.compile(r'^[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\Z')
try:
    string_types = (basestring,)  # noqa: F821 (Python 2.7)
except NameError:
    string_types = (str,)


class Fault(Exception):
    """Safe, non-detailed transport/protocol failure."""


def clock():
    return time.monotonic() if hasattr(time, 'monotonic') else os.times()[4]


def records(obj, label):
    if type(obj) is not dict:
        raise Fault(label + '_OBJECT')
    rows = obj.get('data')
    if (type(rows) is not list or len(rows) > 100 or
            any(type(row) is not dict for row in rows)):
        raise Fault(label + '_SHAPE')
    if any(k in obj for k in ('next', 'nextPage', 'nextUri', 'nextPageUri', 'hasMore')):
        raise Fault(label + '_PARTIAL')
    for meta in [obj] + ([obj['paging']] if 'paging' in obj else []):
        if not isinstance(meta, dict):
            raise Fault(label + '_PAGING')
        if meta is not obj and ('total' not in meta or 'offset' not in meta):
            raise Fault(label + '_PAGING')
        if (type(meta.get('total', len(rows))) is not int or
                meta.get('total', len(rows)) != len(rows) or
                type(meta.get('offset', 0)) is not int or meta.get('offset', 0) != 0 or
                type(meta.get('limit', len(rows))) is not int or meta.get('limit', len(rows)) < len(rows) or
                type(meta.get('totalPages', 1)) is not int or
                meta.get('totalPages', 1) not in ((1,) if rows else (0, 1)) or
                meta.get('next') is not None or meta.get('hasMore', False) is not False or
                any(k in meta for k in ('nextPage', 'nextUri', 'nextPageUri'))):
            raise Fault(label + '_PARTIAL')
    return rows


# ----------------------------------------------------------------------------
# Transport: bounded curl subprocess. No shell, no proxy, HTTP only.
# ----------------------------------------------------------------------------
def _split_response(raw):
    if not raw or len(raw) > MAX_BODY + 8192:
        raise Fault('RESP_SIZE')
    cut = raw.rfind(b'\n')
    if cut < 0:
        raise Fault('RESP_SHAPE')
    status_token = raw[cut + 1:].strip()
    if not status_token.isdigit():
        raise Fault('RESP_STATUS')
    status = int(status_token)
    if status < 100 or status > 599:
        raise Fault('RESP_STATUS')
    rest = raw[:cut]
    pos = rest.find(b'\r\n\r\n')
    sep = 4
    if pos < 0:
        pos = rest.find(b'\n\n')
        sep = 2
    if pos < 0 or pos > 8192:
        raise Fault('HEADER_END')
    header_raw, body = rest[:pos], rest[pos + sep:]
    first = header_raw.split(b'\n', 1)[0].strip().split()
    if (len(first) < 2 or not first[0].startswith(b'HTTP/') or
            first[1] != status_token or len(status_token) != 3):
        raise Fault('RESP_MISMATCH')
    headers = {}
    for line in header_raw.replace(b'\r\n', b'\n').split(b'\n')[1:]:
        if not line or line[:1].isspace() or b':' not in line or b'\r' in line:
            raise Fault('HEADER_FORMAT')
        key, _, val = line.partition(b':')
        try:
            label = key.strip().lower().decode('ascii')
        except UnicodeError:
            raise Fault('HEADER_NAME')
        if not label or key != key.strip():
            raise Fault('HEADER_NAME')
        if label == 'location' and 'location' in headers:
            raise Fault('MULTIPLE_LOCATIONS')
        headers[label] = val.strip().decode('utf-8', 'replace')
    return status, headers, body


class HttpResult(object):
    def __init__(self, status, headers, body):
        self.status = status
        self.headers = headers
        self.body = body


class CurlTransport(object):
    def __init__(self, before_send=None):
        self.base = BASE
        self.clock = clock
        self.before_send = before_send

    def _run(self, args):
        argv = ['curl', '-q', '-g', '-s', '-i', '--noproxy', '*', '--proto', '=http',
                '--connect-timeout', '2', '--max-time', '3',
                '--max-filesize', str(MAX_BODY),
                '--write-out', r'\n%{http_code}'] + list(args)
        try:
            read, out = compat.nbpipe()
        except Exception:
            raise Fault('TOOL_PIPE')
        if 'POST' in args:
            try:
                if self.before_send is None:
                    raise Fault('NOT_ARMED')
                self.before_send()
            except BaseException:
                os.close(read)
                os.close(out)
                raise
        try:
            pid = os.fork()
        except Exception:
            os.close(read)
            os.close(out)
            raise Fault('TOOL_FORK')
        if pid == 0:
            try:
                for sig in (signal.SIGPIPE, signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
                    signal.signal(sig, signal.SIG_DFL)
                os.dup2(os.open('/dev/null', os.O_RDONLY), 0)
                os.dup2(out, 1)
                os.dup2(os.open('/dev/null', os.O_WRONLY), 2)
                for fd in (read, out):
                    if fd > 2:
                        os.close(fd)
                os.execvp(argv[0], argv)
            except BaseException:
                os._exit(127)
        os.close(out)
        chunks = []
        total = 0
        reaped = False
        status = None
        start = self.clock()
        try:
            while True:
                if self.clock() - start >= 6.0:
                    raise Fault('TOOL_TIMER')
                block = compat.take(read, 8192)
                if block is None:
                    if not reaped:
                        done, st = os.waitpid(pid, os.WNOHANG)
                        if done == pid:
                            reaped = True
                            status = st
                    time.sleep(0.01)
                    continue
                if not block:
                    break
                total += len(block)
                if total > MAX_BODY + 8192:
                    raise Fault('TOOL_SIZE')
                chunks.append(block)
            while not reaped:
                done, st = os.waitpid(pid, os.WNOHANG)
                if done == pid:
                    reaped = True
                    status = st
                    break
                if self.clock() - start >= 6.0:
                    raise Fault('TOOL_TIMER')
                time.sleep(0.01)
            if not (os.WIFEXITED(status) and os.WEXITSTATUS(status) == 0):
                raise Fault('TOOL_EXIT')
            return b''.join(chunks)
        finally:
            try:
                os.close(read)
            except Exception:
                pass
            if not reaped:
                try:
                    os.kill(pid, signal.SIGKILL)
                except OSError:
                    pass
                try:
                    os.waitpid(pid, 0)
                except OSError:
                    pass

    def _request(self, args):
        raw = self._run(args)
        status, headers, body = _split_response(raw)
        return HttpResult(status, headers, body)

    def _get_list(self, path):
        result = self._request(['--header', 'Accept: application/json',
                                '--request', 'GET', self.base + path])
        if result.status != 200:
            raise Fault('GET_HTTP_' + str(result.status))
        try:
            obj = bounded.loads(result.body)
        except Exception:
            raise Fault('GET_JSON')
        return records(obj, 'LIGHT')

    def get_queue(self):
        return self._get_list(QUEUE_PATH)

    def get_players(self):
        return self._get_list(PLAYERS_PATH)

    def post_request(self):
        # No externally selectable purpose, URI or payload name.
        payload = ('{"name":"38","purpose":"%s"}' % PURPOSE_URI).encode('ascii')
        result = self._request(['--header', 'Content-Type: application/json',
                                '--header', 'Accept: application/json',
                                '--request', 'POST', '--data-binary', payload,
                                self.base + QUEUE_PATH])
        return result

    def delete_request(self, request_id):
        if not isinstance(request_id, string_types) or not _UUID.match(request_id):
            raise Fault('BAD_ID')
        result = self._request(['--request', 'DELETE',
                                self.base + QUEUE_PATH + request_id])
        return result.status



def location_id(result):
    # A malformed or ambiguous Location must never become a deletion target.
    loc = result.headers.get('location', '')
    if not isinstance(loc, string_types):
        return None
    if loc.endswith('/'):
        loc = loc[:-1]
    if not loc or '?' in loc or '#' in loc:
        return None
    for root in (BASE, '/smartlight/', ''):
        prefix = root + QUEUE_PATH
        if loc.startswith(prefix):
            uid = loc[len(prefix):]
            return uid if _UUID.match(uid) else None
    # A bare UUID is a relative Location at the collection URL.
    return loc if _UUID.match(loc) else None


def queue_ids(rows):
    ids = []
    seen = set()
    for row in rows:
        uid = row.get('id')
        if not isinstance(uid, string_types) or not _ID_RE.match(uid) or uid.lower() in seen:
            raise Fault('QUEUE_ROW_ID')
        if 'uri' in row and row['uri'] not in ('/smartlight/' + QUEUE_PATH + uid,
                                              '/smartlight/' + QUEUE_PATH + uid + '/'):
            raise Fault('QUEUE_ROW_REF')
        seen.add(uid.lower())
        ids.append(uid)
    return ids


def _player_identity(row):
    uid = row.get('id')
    return (isinstance(uid, string_types) and _ID_RE.match(uid) is not None
            and row['uri'] in ('/smartlight/' + PLAYERS_PATH + uid,
                               '/smartlight/' + PLAYERS_PATH + uid + '/')
            and (row['name'] is None or isinstance(row['name'], string_types)
                 or type(row['name']) is int))


def default_only(rows):
    # This exact shape is an observation on 2995, not proof of physical idleness.
    if len(rows) != 1:
        return False
    row = rows[0]
    keys = set(('id', 'name', 'uri', 'isDefault'))
    return set(row) == keys and row['isDefault'] is True and _player_identity(row)


def player_conflict(rows, owned):
    # In the 2995 observations this field referenced the queue, not the
    # catalog. Never select a DELETE target from a player response.
    if default_only(rows):
        return False
    if len(rows) != 1:
        raise Fault('PLAYER_COUNT')
    row = rows[0]
    ref = row.get('currentlyPlayedPurpose')
    if (set(row) != set(('id', 'name', 'uri', 'isDefault', 'currentlyPlayedPurpose')) or
            row.get('isDefault') is not True or type(ref) is not dict or
            not _player_identity(row) or
            set(ref) != set(('id', 'uri', 'name'))):
        raise Fault('PLAYER_UNKNOWN')
    uid = ref.get('id')
    if (not isinstance(uid, string_types) or not _ID_RE.match(uid) or
            ref.get('uri') != '/smartlight/' + QUEUE_PATH + uid):
        raise Fault('PLAYER_REF')
    return not owned or uid.lower() != owned.lower()
