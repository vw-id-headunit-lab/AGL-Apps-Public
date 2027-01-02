# -*- coding: utf-8 -*-
"""Linux / Python 2.7+ primitives for stripped AGL builds."""
from __future__ import absolute_import
import os
import stat
import errno


def nbpipe():
    read, write = os.pipe()
    try:
        fd = os.open('/proc/self/fd/%d' % read, os.O_RDONLY | os.O_NONBLOCK)
        if not os.path.samestat(os.fstat(read), os.fstat(fd)):
            os.close(fd)
            raise ValueError()
        return fd, write
    except BaseException:
        os.close(write)
        raise
    finally:
        os.close(read)


def take(fd, n=1):
    try:
        return os.read(fd, n)
    except OSError as exc:
        if exc.errno == errno.EAGAIN:
            return None
        raise


def token():
    raw = bytearray(os.urandom(16))
    if len(raw) != 16:
        raise ValueError()
    return ''.join('%02x' % b for b in raw)


def retire(path, name):
    # ENXIO on a valid FIFO means the kernel sees no surviving readers.
    # Owner names never repeat. Never remove a replacement owner's marker.
    fifo = path + '/' + name
    if (len(name) != 32 or any(c not in '0123456789abcdef' for c in name)
            or not stat.S_ISDIR(os.lstat(path).st_mode)):
        raise ValueError()
    meta = os.lstat(fifo)
    if not stat.S_ISFIFO(meta.st_mode) or meta.st_nlink != 1:
        raise ValueError()
    try:
        writer = os.open(fifo, os.O_WRONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    except OSError as exc:
        if exc.errno != errno.ENXIO:
            raise
    else:
        os.close(writer)
        return False
    if not os.path.samestat(os.lstat(fifo), meta):
        raise ValueError()
    os.unlink(fifo)
    try:
        os.rmdir(path)
    except OSError as exc:
        # A concurrent rename can replace the now empty directory.
        if exc.errno not in (errno.ENOENT, errno.ENOTEMPTY, errno.EEXIST):
            raise
    return True


class Lease(object):
    def __init__(self, data):
        self.path = data + '/parkloop.lock'
        self.name = token()
        stage = data + '/.id3-start-' + self.name
        os.mkdir(stage, 0o700)
        fifo = stage + '/' + self.name
        self.fd = None
        try:
            os.mkfifo(fifo, 0o600)
            self.fd = os.open(fifo, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
            if hasattr(os, 'set_inheritable'):
                os.set_inheritable(self.fd, True)
            # Publish only after the owner is live. Linux won't replace a
            # nonempty directory, so exactly one contender can win.
            try:
                os.rename(stage, self.path)
            except OSError as exc:
                if exc.errno not in (errno.ENOTEMPTY, errno.EEXIST):
                    raise
                if not stat.S_ISDIR(os.lstat(self.path).st_mode):
                    raise ValueError()
                names = os.listdir(self.path)
                if len(names) != 1 or not retire(self.path, names[0]):
                    raise ValueError()
                os.rename(stage, self.path)
        except BaseException:
            if self.fd is not None:
                os.close(self.fd)
            if os.path.lexists(fifo):
                os.unlink(fifo)
            os.rmdir(stage)
            raise

    def close(self):
        os.close(self.fd)
        try:
            retire(self.path, self.name)
        except (ValueError, OSError):
            # Another contender may have already retired this exact marker.
            # A surviving marker is checked again on the next attempted start.
            pass
