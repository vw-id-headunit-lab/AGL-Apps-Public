# -*- coding: utf-8 -*-
"""2995 • purpose 38. One automatic session per launch. No elapsed session limit."""
from __future__ import absolute_import, unicode_literals, print_function

import errno
import os
import signal
import stat
import sys
import time

import bounded
import compat
import controller
from controller import Fault, CurlTransport, clock

PLUGIN_ID = 'idlight-steady-074'
VERSION = '0.7.15'
# Keep the original namespace so prior receipts remain visible.
OWNER = 'id38-steady-0.7.4'
STATE_NAME = 'idlight-park.state'
MAX_DELETE_ATTEMPTS = 3
POLL = 0.50
CLEAR_SECONDS = 2.0
DISARMED_POLL = 0.4
MAX_GAP = 12.0
MAX_SAMPLE = 2.0
LIGHT_INTERVAL = 0.52
# Read only the named ignition switch. No lock or seat inference.
IGNITION_URL = 'http://[fd53:7cb8:383:3::73]:49525/vehicledynamics/vehicleStates/'
PRESENCE_URL = 'http://[fd53:7cb8:383:3::73]:49525/vehicledynamics/userPresence/'
PRESENCE_INTERVAL = 1.5
# Sustained presence read failure: after this many seconds of consecutive
# failures we can no longer confirm the driver is in the car, so we withdraw
# conservatively instead of keeping the light on forever.
PRESENCE_FAIL_SECONDS = 10.0
# userState enum from the OEM vehicledynamics 0.2.2 spec.
AWAY_STATES = ('DriverExit', 'DriverAbsent')
PRESENT_STATES = ('DriverEntry', 'DriverPresent', 'DriverPresentVerified', 'DriverExitIntent')
# States that mean the driver is back in the car. DriverExitIntent is
# deliberately excluded: it means "intends to leave", not "came back".
RETURN_STATES = ('DriverEntry', 'DriverPresent', 'DriverPresentVerified')
STOP = None


class GateError(Exception):
    pass


class Cancelled(Exception):
    pass


class MonitoringTimeout(Fault):
    """Discard timing data and recheck eligibility only after verified cleanup."""


class Away(Exception):
    """Driver has left the vehicle: withdraw and exit, no DISARMED wait."""


def say(message):
    try:
        data = ('[PARKLOOP] ' + message + '\n').encode('utf-8')
    except Exception:
        data = b'[PARKLOOP] LOG-ERROR\n'
    try:
        os.write(1, data)
    except Exception:
        pass


def _text(value):
    if isinstance(value, controller.string_types):
        return value
    return None


def _purpose_name_value(value):
    if isinstance(value, controller.string_types):
        return str(value)
    if type(value) is int:
        return str(value)
    if type(value) is float and value == 38.0:
        return '38'
    return None


def check_purpose(transport):
    # Only descend through known single-resource envelopes.
    res = transport._request(['--header', 'Accept: application/json', '--request', 'GET',
                              controller.BASE + controller.PURPOSE_URI.split('/smartlight/')[1]])
    if res.status != 200:
        raise Fault('PURPOSE_HTTP')
    try:
        current = bounded.loads(res.body)
    except Exception:
        raise Fault('PURPOSE_JSON')
    observed = False
    anchored = False
    for depth in range(4):
        if type(current) is list and len(current) == 1:
            current = current[0]
        if type(current) is not dict:
            raise Fault('PURPOSE_SHAPE')
        if 'id' in current and current['id'] != controller.PURPOSE_URI.rsplit('/', 1)[1]:
            raise Fault('PURPOSE_ID')
        if 'uri' in current:
            uri = _text(current.get('uri'))
            if uri not in (controller.PURPOSE_URI, controller.PURPOSE_URI + '/'):
                raise Fault('PURPOSE_URI')
        if 'id' in current or 'uri' in current:
            anchored = True
        if any(k in current for k in ('next', 'nextPage', 'nextUri', 'nextPageUri', 'hasMore')):
            raise Fault('PURPOSE_PARTIAL')
        if any(k in current for k in ('paging', 'total', 'offset', 'totalPages')):
            controller.records(dict(current, data=[{}]), 'PURPOSE')
        for key in ('name', 'purposeId'):
            if key in current:
                if _purpose_name_value(current[key]) != '38':
                    raise Fault('PURPOSE_NUMBER')
                observed = True
        children = [k for k in ('data', 'attributes') if k in current]
        if not children:
            if observed and anchored:
                return
            break
        if len(children) != 1:
            break
        current = current[children[0]]
    raise Fault('PURPOSE_UNKNOWN')


def read_ignition(transport):
    """Accept a unique, exact ignition switch on a complete single page."""
    res = transport._request(['--header', 'Accept: application/json',
                              '--request', 'GET', IGNITION_URL])
    if res.status != 200:
        raise Fault('IGNITION_HTTP_' + str(res.status))
    try:
        obj = bounded.loads(res.body)
    except Exception:
        raise Fault('IGNITION_JSON')
    rows = controller.records(obj, 'IGNITION')
    matches = []
    for row in rows:
        name = _text(row.get('name'))
        if not name or not name.strip():
            raise Fault('IGNITION_NAME')
        if name.strip().lower() == 'ignition':
            matches.append(row)
    if not matches:
        raise Fault('IGNITION_MISSING')
    if len(matches) != 1 or matches[0]['name'] != 'ignition':
        raise Fault('IGNITION_NOT_UNIQUE')
    state = _text(matches[0].get('switchValue'))
    if state not in ('ON', 'OFF', 'IDLE', 'BLINKING'):
        raise Fault('IGNITION_VALUE')
    return state


def read_user_states(transport):
    """Return the list of userState strings. Raises Fault when unreadable."""
    res = transport._request(['--header', 'Accept: application/json',
                              '--request', 'GET', PRESENCE_URL])
    if res.status != 200:
        raise Fault('PRESENCE_HTTP_' + str(res.status))
    try:
        obj = bounded.loads(res.body)
    except Exception:
        raise Fault('PRESENCE_JSON')
    rows = controller.records(obj, 'PRESENCE')
    states = []
    for row in rows:
        state = _text(row.get('userState'))
        if state is None:
            raise Fault('PRESENCE_STATE')
        states.append(state)
    if not states:
        raise Fault('PRESENCE_EMPTY')
    return states


def is_away(states):
    """Keep the original driver-state rules on the fallback path."""
    if any(state in PRESENT_STATES for state in states):
        return False
    return any(state in AWAY_STATES for state in states)


def _tmp_dir():
    tmp = os.environ.get('PLUGIN_TMP_DIR', '')
    if tmp.startswith('/') and os.path.isdir(tmp):
        return tmp
    return None


def _write_atomic(path, data):
    tmp = path + '.tmp'
    try:
        if os.path.lexists(tmp):
            os.unlink(tmp)
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            if os.write(fd, data) != len(data):
                raise OSError('short')
            os.fsync(fd)
        finally:
            os.close(fd)
        os.rename(tmp, path)
        return True
    except Exception:
        try:
            if os.path.lexists(tmp):
                os.unlink(tmp)
        except Exception:
            pass
        return False


def _remove_file(path):
    try:
        os.unlink(path)
    except OSError as exc:
        return exc.errno == errno.ENOENT
    return True


def _write_ready(tmp):
    return _write_atomic(os.path.join(tmp, 'ready'),
                         ('READY pid=%s %s %s\n' % (os.getpid(), PLUGIN_ID, VERSION)).encode('ascii'))


def _write_status(tmp, ok, detail=''):
    if not tmp:
        return False
    if ok:
        data = b'CLEAN\n'
    else:
        data = ('FAILED: ' + (detail or 'parkloop unconfirmed') + '\n').encode('utf-8')
    return _write_atomic(os.path.join(tmp, 'cleanup.status'), data)


def read_small(path, limit, allow_empty=False):
    try:
        meta = os.lstat(path)
    except OSError as exc:
        if exc.errno == errno.ENOENT:
            return None
        raise Fault('FILE_STAT')
    minimum = 0 if allow_empty else 1
    if not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1 or not minimum <= meta.st_size <= limit:
        raise Fault('FILE_SHAPE')
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        raw = os.read(fd, limit + 1)
        if (not os.path.samestat(os.fstat(fd), meta) or len(raw) != meta.st_size or
                not os.path.samestat(os.lstat(path), meta) or os.read(fd, 1)):
            raise Fault('FILE_CHANGED')
        return raw
    finally:
        os.close(fd)


def continuity_clock(source):
    # Both sources include suspend. Never compare wall time or mix sources
    # in one monitoring round, including on older Python runtimes.
    try:
        if source == 'CLOCK_BOOTTIME':
            stamp = time.clock_gettime(time.CLOCK_BOOTTIME)
        elif source == 'PROC_UPTIME':
            with open('/proc/uptime', 'rb') as stream:
                line = stream.read(96)
            fields = line.split()
            if len(fields) != 2 or not line.endswith(b'\n'):
                raise ValueError()
            whole, dot, fraction = fields[0].partition(b'.')
            if not (whole.isdigit() and dot and fraction.isdigit()):
                raise ValueError()
            stamp = float(fields[0])
        else:
            raise ValueError()
        if 0.0 <= stamp < float('inf'):
            return stamp
    except (AttributeError, IOError, OSError, TypeError, ValueError, OverflowError):
        pass
    raise MonitoringTimeout('CLOCK_READ source=' + source)


def clock_reversed(source, delta):
    raise MonitoringTimeout('CLOCK_BACKWARD source=%s delta=%.6fs' % (source, delta))


def sync_dir(path):
    fd = os.open(os.path.dirname(path), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def delete_own(transport, request_id, sleep):
    """Check only the HTTP result. Separate reads must verify withdrawal."""
    for attempt in range(1, MAX_DELETE_ATTEMPTS + 1):
        try:
            status = transport.delete_request(request_id)
        except (Fault, OSError, IOError):
            say('DELETE_FAULT id=%s attempt=%d/%d' % (request_id, attempt, MAX_DELETE_ATTEMPTS))
            status = None
        if status in (200, 204, 404):
            say('DELETE id=%s http=%s (verification pending)' % (request_id, status))
            return True
        if status == 202:
            say('DELETE_PENDING id=%s http=202 attempt=%d/%d' % (request_id, attempt, MAX_DELETE_ATTEMPTS))
        elif status is not None and status not in (408, 429) and not (500 <= status < 600):
            say('DELETE_REJECTED id=%s http=%s' % (request_id, status))
            return False
        else:
            say('DELETE_RETRY id=%s http=%s attempt=%d/%d' % (
                request_id, str(status), attempt, MAX_DELETE_ATTEMPTS))
        if attempt < MAX_DELETE_ATTEMPTS:
            sleep(0.6 * attempt)
    return False


def _on_signal(signum, frame):
    global STOP
    if STOP is None:
        STOP = signum


def validate_effect(pkg):
    try:
        info = bounded.loads(read_small(os.path.join(pkg, 'effect.json'), 1024))
    except Exception:
        raise Fault('BAD_EFFECT')
    if info != dict(mode='steady', purpose_uuid=controller.PURPOSE_URI.split('/')[-1],
                    purpose_name='38', run_name=OWNER, plugin_id=PLUGIN_ID):
        raise Fault('WRONG_EFFECT')


def encode_record(key):
    # Maintain v2, including the old stable run_name, across restarts.
    head = '{"v":2,"mode":"steady","run_name":"' + OWNER + '",'
    if key == 'pending':
        return (head + '"stage":"pending"}').encode('ascii')
    if not isinstance(key, controller.string_types) or not controller._UUID.match(key):
        raise Fault('RECORD_BAD_ID')
    return (head + '"stage":"active","request_id":"' + key + '"}').encode('ascii')


def read_record(path):
    raw = read_small(path, 4096)
    if raw is None:
        return None
    try:
        obj = bounded.loads(raw)
        key = 'pending' if obj.get('stage') == 'pending' else obj.get('request_id')
        if type(obj.get('v')) is not int or obj != bounded.loads(encode_record(key)):
            raise Fault('RECORD_FOREIGN')
        return key
    except Exception:
        raise Fault('RECORD_INVALID')


def state_key(path):
    """Only committed receipts count. A temp file is never a source of authority."""
    if not os.path.isdir(os.path.dirname(path)):
        raise Fault('DATA_UNAVAILABLE')
    primary, backup = read_record(path), read_record(path + '.receipt')
    if backup == 'pending' or (backup and primary not in (None, 'pending', backup)):
        raise Fault('RECORD_CONFLICT')
    key = backup or primary
    for item in (path, path + '.receipt'):
        residue = read_small(item + '.tmp', 4096, allow_empty=True)
        if residue is not None:
            # A committed backup survives a kill while replacing pending.
            # Ignore only an exact prefix of the same record, never a new id.
            if not key or key == 'pending' or not encode_record(key).startswith(residue):
                raise Fault('RECORD_INCOMPLETE')
    return key


def persist(path, key):
    raw = encode_record(key)
    if not _write_atomic(path, raw) or read_small(path, 4096) != raw:
        raise Fault('RECORD_WRITE')
    sync_dir(path)


def commit_receipt(path, key):
    # Journal the returned id separately before replacing the pending marker.
    # Still try the primary if the second file cannot be created (e.g. ENOSPC).
    failed = False
    for item in (path + '.receipt', path):
        try:
            persist(item, key)
        except Exception:
            failed = True
    if failed or state_key(path) != key:
        raise Fault('RECEIPT_WRITE')


def forget(path, key):
    if state_key(path) != key:
        raise Fault('RECORD_CHANGED')
    # Keep a valid id present until the last unlink. Never remove a different id.
    files = [path + '.tmp', path + '.receipt.tmp', path, path + '.receipt']
    for item in files:
        if not _remove_file(item):
            raise Fault('RECORD_REMOVE')
    sync_dir(path)
    if state_key(path) is not None:
        raise Fault('RECORD_REMAINS')


def has_id(ids, uid):
    return any(key.lower() == uid.lower() for key in ids)


def verify_absent(t, uid):
    # No POST here, including on SIGTERM. A foreign request can stay visible.
    # If both readings are clear, let this observation start the quiet period.
    quiet = None
    for index in (1, 2):
        time.sleep(LIGHT_INTERVAL)
        ids = controller.queue_ids(t.get_queue())
        stamp = clock()
        if has_id(ids, uid):
            raise Fault('QUEUE_PRESENT')
        time.sleep(LIGHT_INTERVAL)
        rows = t.get_players()
        default = controller.default_only(rows)
        if not default and not controller.player_conflict(rows, uid):
            raise Fault('PLAYER_PRESENT')
        if ids or not default:
            quiet = None
        elif quiet is None:
            quiet = stamp
        say('VERIFY_%d own_absent queue+player physical=UNVERIFIED' % index)
    return quiet


class Receipt(object):
    """One in-flight request at a time. Exactly one bounded release per attempt."""
    def __init__(self, path):
        self.path = path
        self.uid = None
        self.failed = False
        self.durable = False

    def begin(self):
        if self.uid or self.failed or state_key(self.path) is not None:
            raise Fault('ALREADY_RECORDED')
        persist(self.path, 'pending')

    def accept(self, result):
        if result.status not in (200, 201, 202):
            raise Fault('REQUEST_UNCERTAIN_' + str(result.status))
        uid = controller.location_id(result)
        if not uid:
            raise Fault('LOCATION_UNCERTAIN')
        # Even if persistence or a later check fails, finally still owns this id.
        self.uid = uid
        commit_receipt(self.path, uid)
        self.durable = True

    def withdraw(self):
        if self.failed or not self.uid:
            raise Fault('NO_FRESH_RECEIPT')
        self.failed = True
        uid = self.uid
        if not self.durable:
            # One repair attempt. Even an unrecoverable disk error cannot prevent
            # targeted withdrawal of the in-memory Location.
            try:
                if state_key(self.path) == 'pending':
                    commit_receipt(self.path, uid)
            except Exception:
                say('RECEIPT_IO 仅根据本次回执尝试撤销。')
        t = CurlTransport()  # unarmed, cannot submit
        if not delete_own(t, uid, time.sleep):
            raise Fault('REVOKE_FAILED')
        quiet = verify_absent(t, uid)
        key = state_key(self.path)
        if key == uid or (not self.durable and key == 'pending'):
            forget(self.path, key)
        else:
            raise Fault('RECORD_CHANGED')
        self.uid = None
        self.failed = self.durable = False
        say('REVOKE_VERIFIED physical=UNVERIFIED')
        return quiet

    def finish(self):
        if self.failed:
            raise Fault('REVOKE_UNCONFIRMED')
        if self.uid:
            self.withdraw()
        if state_key(self.path) is not None:
            raise Fault('PENDING_UNKNOWN')

    def recover(self, key):
        if key == 'pending':
            raise Fault('PENDING_UNKNOWN')
        if key:
            self.uid = key
            self.durable = True
            self.withdraw()
        self.finish()


class Session(object):
    def __init__(self, receipt):
        self.receipt = receipt
        self.started = clock()
        self.count = 0
        self.recent = []
        self.t = CurlTransport(self.before_send)
        self.reset_monitor()

    def reset_monitor(self):
        # Keep the receipt, session clock and submission limit across rounds.
        self.monitor_source = 'CLOCK_BOOTTIME'
        try:
            self.last_check = continuity_clock(self.monitor_source)
        except MonitoringTimeout:
            self.monitor_source = 'PROC_UPTIME'
            self.last_check = continuity_clock(self.monitor_source)
        self.log('CLOCK_SOURCE %s max_gap=%.1fs' % (self.monitor_source, MAX_GAP))
        self.armed = False
        self.dispatched = False
        self.sample = None
        self.seen = False
        self.missing = 0
        self.quiet_since = None
        self.last_reason = 'start'
        self.last_light = None
        self.purpose_checked = None
        self.last_queue = None
        self.busy = False
        self.last_gate = None
        self.ignition_status = None
        self.presence_checked = None
        self.presence_fail_since = None
        self.starting = True
        self.absent_once = False

    def pace(self):
        # Pace routine reads and submissions. Never hold up withdrawal.
        self.check()
        if self.last_light is not None:
            elapsed = clock() - self.last_light
            if elapsed < 0:
                clock_reversed('pace', elapsed)
            if elapsed < LIGHT_INTERVAL:
                time.sleep(LIGHT_INTERVAL - elapsed)
        self.check()
        self.last_light = clock()

    def log(self, text):
        say('t=%.2fs %s' % (clock() - self.started, text))

    def check(self):
        if STOP is not None:
            raise Cancelled('STOP')
        now = continuity_clock(self.monitor_source)
        gap = now - self.last_check
        if gap > MAX_GAP:
            raise MonitoringTimeout('MONITOR_GAP source=%s gap=%.6fs limit=%.1fs' %
                                    (self.monitor_source, gap, MAX_GAP))
        if gap < 0:
            clock_reversed(self.monitor_source, gap)
        self.last_check = now
        if self.sample is not None:
            age = clock() - self.sample
            if age > MAX_SAMPLE:
                raise MonitoringTimeout('SAMPLE_STALE age=%.6fs limit=%.1fs' %
                                        (age, MAX_SAMPLE))
            if age < 0:
                clock_reversed('sample', age)
            if not (age >= 0):
                raise Fault('SAMPLE_STALE')

    def before_send(self):
        # Called from the transport immediately before the POST fork.
        if (not self.armed or self.dispatched or self.sample is None or
                self.quiet_since is None or clock() - self.quiet_since < CLEAR_SECONDS):
            raise Fault('NOT_ARMED')
        self.check()
        if self.last_queue is None or not 0 <= clock() - self.last_queue <= 1.0:
            raise Fault('QUEUE_STALE')
        if (self.purpose_checked is None or
                not 0 <= clock() - self.purpose_checked <= 6.0):
            raise Fault('PURPOSE_STALE')
        self.dispatched = True

    def sample_vehicle(self):
        # Space out consecutive samples, including the final refresh.
        # This timer does not check parking conditions.
        if self.last_gate is not None:
            elapsed = clock() - self.last_gate
            if elapsed < 0:
                clock_reversed('sample_interval', elapsed)
            if elapsed < 1.0:
                time.sleep(1.0 - elapsed)
        self.check()
        self.last_gate = self.sample = clock()

    def _presence_failed(self, exc):
        # A short read failure keeps the light (do not guess on a blip).
        # A sustained failure withdraws: we can no longer confirm the state.
        if self.presence_fail_since is None:
            self.presence_fail_since = self.presence_checked
        span = self.presence_checked - self.presence_fail_since
        if span >= PRESENCE_FAIL_SECONDS:
            say('PRESENCE_FAIL_SUSTAINED %s span=%.1fs 无法确认在场，保守撤灯。' % (
                _reason(exc), span))
            raise Away('presence_unavailable')
        action = '等待在场确认，暂不投递。' if self.starting else '保持点亮。'
        say('PRESENCE_READ_FAIL %s span=%.1fs/%.0fs %s' % (
            _reason(exc), span, PRESENCE_FAIL_SECONDS, action))

    def check_ignition(self):
        # Shared by normal monitoring, AWAY_WAIT and DISARMED_WAIT.
        # Check stop and clock continuity outside the transport error handler.
        started = clock()
        try:
            state = read_ignition(self.t)
        except (Fault, OSError, IOError) as exc:
            state = 'UNKNOWN/' + _reason(exc)
        self.check()
        elapsed = clock() - started
        if elapsed < 0:
            clock_reversed('ignition_interval', elapsed)
        if elapsed > MAX_SAMPLE:
            state = 'UNKNOWN/IGNITION_STALE'
        if state != self.ignition_status:
            if state == 'ON':
                self.log('IGNITION_ON ignition=ON 跳过驾驶员查询。')
            else:
                self.log('IGNITION_FALLBACK ignition=%s 改查驾驶员。' % state)
        self.ignition_status = state
        return state == 'ON'

    def check_presence(self):
        # Throttle the pair together. Recheck before an ignition-based POST.
        now = clock()
        if (self.presence_checked is not None and
                0 <= now - self.presence_checked < PRESENCE_INTERVAL and
                not (self.ignition_status == 'ON' and self.receipt.uid is None
                     and self.quiet_since is not None)):
            return not self.starting
        self.pace()
        was_on = self.ignition_status == 'ON'
        # No lighting data has been sampled yet. Time the switch separately
        # so a failed optional GET cannot age the driver fallback sample.
        self.sample = None
        self.presence_checked = clock()
        if self.check_ignition():
            self.sample = self.presence_checked
            self.presence_fail_since = None
            self.absent_once = False
            self.starting = False
            return True
        # The two vehicle reads are one serial decision, as in wait_return.
        # Keep the original light polling cadence on the fallback path.
        self.sample = clock()
        try:
            states = read_user_states(self.t)
        except (Fault, OSError, IOError) as exc:
            self.check()
            self.absent_once = False
            if was_on:
                # The previous ON sample gave us no evidence of a driver.
                raise Away('ignition_driver_unconfirmed')
            self._presence_failed(exc)
            return not self.starting
        self.presence_fail_since = None
        self.check()
        away = is_away(states)
        if was_on and not away and not any(s in RETURN_STATES for s in states):
            raise Away('ignition_driver_unconfirmed')
        if self.starting:
            # Unlock can start the host before the driver gets in. Do not
            # submit anything between the two distinct absence readings.
            if away and 'DriverExit' not in states:
                if not self.absent_once:
                    self.absent_once = True
                    self.log('COLD_ABSENT 1/2 启动时未见驾驶员，等待复核，不投递。')
                    return False
                self.log('COLD_ABSENT 2/2 连续两次未见驾驶员。')
            elif not away and not any(s in RETURN_STATES for s in states):
                self.absent_once = False
                return False
            self.starting = False
        if away:
            self.log('AWAY userState=%s' % ','.join(states))
            raise Away('user_left')
        return True

    def submit(self):
        self.check()
        now = clock()
        self.recent[:] = [s for s in self.recent if now - s < 60.0]
        if len(self.recent) >= 6:
            raise Fault('RAPID_REPOST')
        # Refresh the sample timestamp inside the last light-service gap.
        # No vehicle state is read, so nothing here can authorize or block
        # a submission on parking conditions.
        self.sample_vehicle()
        self.pace()
        if not 0 <= clock() - self.last_queue <= 1.0:
            raise Fault('QUEUE_STALE')
        self.receipt.begin()
        self.dispatched = False
        self.armed = True
        try:
            self.check()
            result = self.t.post_request()
        except Exception:
            # Only failures known to precede dispatch may erase pending.
            if not self.dispatched:
                forget(self.receipt.path, 'pending')
            raise
        finally:
            self.armed = False
        self.receipt.accept(result)
        # The pre-send sample was consumed at dispatch. The response time
        # belongs to the monitoring gap, never to the next decision.
        self.sample = None
        self.count += 1
        self.recent.append(now)
        self.purpose_checked = None
        self.seen = False
        self.missing = 0
        self.quiet_since = None
        self.log('%s id=%s purpose=38 reason=%s' % (
            'POST' if self.count == 1 else 'REPOST', self.receipt.uid, self.last_reason))
        self.check()

    def release(self, reason):
        self.quiet_since = None
        self.last_reason = reason
        quiet = self.receipt.withdraw()
        self.last_light = clock()
        # The old request was checked absent. No active request to maintain.
        # Stop or a monitoring gap during withdrawal cancels restoration.
        self.sample = None
        self.check()
        if reason == 'foreign':
            self.log('YIELDED')
        if quiet is not None:
            self.clear_start(quiet)
        self.seen = False
        self.missing = 0

    def clear_start(self, when):
        self.quiet_since = when
        self.busy = False
        self.log('CLEAR_START queue_empty_at=%.3f wait_min=2s' % (when - self.started))

    def defer(self):
        if self.quiet_since is not None:
            self.log('CLEAR_RESET')
        self.quiet_since = None
        if not self.busy:
            self.busy = True
            self.log('WAIT_BUSY 原车或其他请求在用，等待提示结束。')

    def step(self):
        self.sample_vehicle()
        if not self.check_presence():
            return
        uid = self.receipt.uid
        final = uid is None and self.quiet_since is not None
        player_busy = False
        # Check the fixed 38 resource when beginning a new candidate.
        # During a long busy period, refresh it in the final sample instead.
        need_purpose = (uid is None and (final or not self.busy) and
                        (self.purpose_checked is None or
                         clock() - self.purpose_checked >= 4.0))
        if need_purpose:
            self.pace()
            check_purpose(self.t)
            self.check()
            self.purpose_checked = clock()
        if final:
            # Recheck the queue mid-window whenever that time slot is
            # free. The final queue and player checks are mandatory.
            if not need_purpose:
                self.pace()
                middle = controller.queue_ids(self.t.get_queue())
                self.check()
                if middle:
                    self.defer()
                    return
            self.pace()
            rows = self.t.get_players()
            self.check()
            if controller.player_conflict(rows, None):
                self.defer()
                return
        self.pace()
        ids = controller.queue_ids(self.t.get_queue())
        stamp = clock()
        self.check()
        present = bool(uid and has_id(ids, uid))
        others = len(ids) - int(present)
        # With an active request a queue conflict goes straight to withdrawal.
        if not final and not others:
            self.pace()
            rows = self.t.get_players()
            self.check()
            player_busy = controller.player_conflict(rows, uid)
        if others or player_busy:
            if uid:
                self.log('YIELD foreign=%d player_conflict=%d' % (others, player_busy))
                self.release('foreign')
            else:
                self.defer()
            return
        if uid:
            if present:
                if self.missing:
                    self.log('OWN_VISIBLE_AGAIN')
                self.seen = True
                self.missing = 0
                return
            self.missing += 1
            self.log('OWN_MISSING sample=%d receipt=kept' % self.missing)
            if self.missing == 1:
                return
            if not self.seen:
                raise Fault('OWN_NEVER_SEEN')
            if not controller.default_only(rows):
                raise Fault('PLAYER_STILL_OWN')
            # Two misses do not authorize a duplicate. Revoke, verify, then
            # check the full quiet period before any restoration.
            self.log('OWN_GONE provisional')
            self.release('missing_twice')
            return
        if not controller.default_only(rows):
            raise Fault('PLAYER_UNKNOWN')
        if self.quiet_since is None:
            self.clear_start(stamp)
            return
        elapsed = stamp - self.quiet_since
        if elapsed < 0:
            clock_reversed('quiet_interval', elapsed)
        if elapsed >= CLEAR_SECONDS:
            self.last_queue = stamp
            self.log('CLEAR_OK queue_empty_span=%.3fs' % elapsed)
            self.submit()

    def run(self):
        recovering = False
        while True:
            try:
                if recovering:
                    self.wait_return()
                return self.run_round()
            except MonitoringTimeout as exc:
                self.log('ABORT ' + _reason(exc))
                # Any uncertainty here propagates to the original hard stop.
                self.receipt.finish()
                if STOP is not None:
                    raise Cancelled('STOP')
                self.reset_monitor()
                self.log('DISARMED_WAIT %s 清理已核实，等待点火或上车。' % _reason(exc))
                recovering = True

    def run_round(self):
        # Retirement is event driven. A visible own request is never renewed
        # on a clock. All restoration paths need new verified observations.
        while True:
            self.check()
            try:
                self.step()
            except Away as exc:
                # Driver left: withdraw, then keep the process alive and wait
                # for them to come back. autostart only fires when BetterMEB
                # restarts, so a short unlock-and-reenter on the same day would
                # otherwise never bring the strip back.
                self.leave(str(exc))
            self.sample = None
            self.check()
            time.sleep(POLL)

    def leave(self, reason):
        self.log('AWAY %s' % reason)
        # Clear the sample clock even when there is no receipt to withdraw:
        # wait_return() calls check(), which rejects a stale sample.
        self.sample = None
        if self.receipt.uid:
            self.release('away')
        self.wait_return()

    def wait_return(self):
        # Stay alive while the driver is away. No POST, no queue maintenance.
        self.log('AWAY_WAIT 离车等待中，先查点火，未确认 ON 才查驾驶员。')
        while True:
            self.check()
            time.sleep(PRESENCE_INTERVAL)
            self.check()
            if self.check_ignition():
                self.log('RETURN_IGNITION ignition=ON 重新核对灯效。')
                self.last_reason = 'ignition'
            else:
                try:
                    states = read_user_states(self.t)
                except (Fault, OSError, IOError) as exc:
                    say('AWAY_WAIT_READ_FAIL %s 继续等待，不恢复。' % _reason(exc))
                    continue
                self.check()
                if not any(state in RETURN_STATES for state in states):
                    self.log('AWAY_WAIT userState=%s 仍离车。' % ','.join(states))
                    continue
                self.log('RETURN userState=%s 上车，重新核对灯效。' % ','.join(states))
                self.last_reason = 'return'
            self.presence_checked = None
            self.presence_fail_since = None
            self.quiet_since = None
            self.sample = None
            self.check()
            return


def _acquire(data):
    # Share the directory name with 0.7.4. Its rmdir cannot remove a live FIFO.
    # A legacy owner may be retired only with positive proof its process ended.
    lockdir = os.path.join(data, 'parkloop.lock')
    try:
        st = os.lstat(lockdir)
    except OSError as exc:
        if exc.errno != errno.ENOENT:
            raise
    else:
        if not stat.S_ISDIR(st.st_mode):
            raise Fault('LOCK_TYPE')
        name = os.path.join(lockdir, 'owner')
        marker = read_small(name, 512)
        if marker:
            fields = marker.decode('ascii').split()
            if len(fields) != 3 or not fields[0].isdigit() or int(fields[0]) <= 0:
                raise Fault('LOCK_UNKNOWN')
            pid = int(fields[0])
            try:
                os.kill(pid, 0)
            except OSError as exc:
                if exc.errno != errno.ESRCH:
                    raise
            else:
                raise Fault('LEGACY_OWNER')
            if read_small(name, 512) != marker or not os.path.samestat(os.lstat(lockdir), st):
                raise Fault('LOCK_CHANGED')
            os.unlink(name)
    return compat.Lease(data)


def _reason(exc):
    return str(exc) if isinstance(exc, (Fault, GateError, Cancelled)) else type(exc).__name__


def manage(args, pkg, tmp, path):
    receipt = Receipt(path)
    ready = os.path.join(tmp, 'ready')
    status = os.path.join(tmp, 'cleanup.status')
    ok = False
    rc = 0
    detail = 'unconfirmed'
    try:
        if not _remove_file(status) or not _remove_file(ready):
            raise Fault('STALE_RECEIPT')
        key = state_key(path)
        if args == ['cleanup']:
            say('CLEANUP 仅核对已有回执。')
            receipt.recover(key)
            ok = True
        else:
            # A previous request prevents all startup I/O with the vehicle.
            # Only the separate cleanup entry may recover a saved id.
            if key == 'pending':
                raise Fault('PENDING_UNKNOWN')
            if key is not None:
                raise Fault('BLOCKED_OLD')
            ok = True
            validate_effect(pkg)
            if not _write_ready(tmp):
                raise Fault('READY_WRITE')
            say('P01 v%s 点火优先，自动核对并申请 38 号，不限时。挂挡前点停止并核对熄灭。' % VERSION)
            # A launch always has at most one session. If it ends without a
            # stop signal, stay locally idle so the daemon is not restarted.
            if STOP is None:
                ok = False
                try:
                    Session(receipt).run()
                except Cancelled as exc:
                    say('INTERRUPT ' + _reason(exc))
                except Exception as exc:
                    say('ABORT ' + _reason(exc))
                finally:
                    receipt.finish()
                    ok = True
                say('ROUND_END 本轮结束，请核对实灯。')
            if STOP is None:
                say('DISARMED 本轮已停用，不再查询或补亮。请点停止。')
                while STOP is None:
                    time.sleep(DISARMED_POLL)
            ok = False
            receipt.finish()
            ok = True
    except Exception as exc:
        detail = _reason(exc)
        say(('ABORT ' if ok else 'CLEANUP_FAILED ') + detail)
        rc = 3
    finally:
        if not _remove_file(ready):
            detail = 'READY_REMOVE'
            ok = False
        if not _write_status(tmp, ok, detail):
            say('FAILED STATUS_WRITE')
            ok = False
        say('PARKLOOP_END cleanup_checked=%s physical=UNVERIFIED' %
            ('ok' if ok else 'unconfirmed'))
    return rc if ok else 2


def main(argv=None):
    global STOP
    STOP = None
    for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        signal.signal(sig, _on_signal)
    args = sys.argv[1:] if argv is None else argv
    if args not in (['start'], ['cleanup']) or os.environ.get('PLUGIN_ID') != PLUGIN_ID:
        return 64
    data = os.environ.get('PLUGIN_DATA_DIR', '')
    tmp = _tmp_dir()
    pkg = os.environ.get('PLUGIN_DIR', '')
    dirs = (tmp, data, pkg)
    if (not all(d and d.startswith('/') and os.path.isdir(d) and
                not os.path.islink(d) for d in dirs) or
            len(set(os.path.realpath(d) for d in dirs)) != 3):
        say('E01 受管目录无效。')
        return 64
    try:
        lock = _acquire(data)
    except Exception:
        say('E04 已有实例或锁无法核实。')
        return 3
    try:
        return manage(args, pkg, tmp, os.path.join(data, STATE_NAME))
    finally:
        lock.close()


if __name__ == '__main__':
    sys.exit(main())
