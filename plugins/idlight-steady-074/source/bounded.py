# -*- coding: utf-8 -*-
"""Small strict JSON subset for a stripped-down Python without json or re.
Only handles in-memory replies. No evaluation or string-to-command conversion.
"""
from __future__ import absolute_import, unicode_literals
try:
    character = unichr
except NameError:
    character = chr

ESC = {'"':'"', '\\':'\\', '/':'/', 'b':'\b', 'f':'\f', 'n':'\n', 'r':'\r', 't':'\t'}


class Bad(ValueError):
    pass


class Reader(object):
    def __init__(self, raw):
        if not raw or len(raw) > 131072:
            raise Bad()
        try:
            self.text = raw.decode('utf-8')
        except UnicodeError:
            raise Bad()
        self.pos = self.tokens = 0
        self.end = len(self.text)

    def peek(self):
        return self.text[self.pos] if self.pos < self.end else '\0'

    def skip(self):
        while self.peek() in ' \t\r\n':
            self.pos += 1

    def take(self, c):
        if self.peek() != c:
            return False
        self.pos += 1
        return True

    def string(self):
        if not self.take('"'):
            raise Bad()
        out = []
        while not self.take('"'):
            c = self.peek()
            self.pos += 1
            if ord(c) < 32 or 0xd800 <= ord(c) <= 0xdfff or len(out) >= 1024:
                raise Bad()
            if c == '\\':
                c = self.peek()
                self.pos += 1
                if c == 'u':
                    hx = self.text[self.pos:self.pos+4]
                    self.pos += 4
                    if len(hx) != 4 or any(ch not in '0123456789abcdefABCDEF' for ch in hx):
                        raise Bad()
                    n = int(hx, 16)
                    # Unsupported UTF-16 pairs fail closed on both Python versions.
                    if 0xd800 <= n <= 0xdfff:
                        raise Bad()
                    c = character(n)
                elif c in ESC:
                    c = ESC[c]
                else:
                    raise Bad()
            out.append(c)
        return ''.join(out)

    def digits(self):
        start = self.pos
        while self.peek() in '0123456789':
            self.pos += 1
            if self.pos - start > 18:
                raise Bad()
        if start == self.pos:
            raise Bad()

    def number(self):
        start = self.pos
        self.take('-')
        if not self.take('0'):
            self.digits()
        dec = self.take('.')
        if dec:
            self.digits()
        if self.peek() in 'eE':
            dec = True
            self.pos += 1
            if self.peek() in '+-':
                self.pos += 1
            exponent = self.pos
            self.digits()
            if self.pos-exponent > 2:
                raise Bad()
        s = self.text[start:self.pos]
        # At most 18+18 significant digits and 2 exponent digits, so a
        # nonzero mantissa cannot underflow to zero or overflow to infinity.
        return float(s) if dec else int(s)

    def read(self, depth=0):
        self.tokens += 1
        if self.tokens > 10000 or depth > 16:
            raise Bad()
        self.skip()
        c = self.peek()
        if c == '"':
            return self.string()
        if c in '{[':
            obj = c == '{'
            self.pos += 1
            end = '}' if obj else ']'
            result = {} if obj else []
            self.skip()
            if self.take(end):
                return result
            while True:
                self.skip()
                if obj:
                    k = self.string()
                    self.skip()
                    if k in result or not self.take(':'):
                        raise Bad()
                    result[k] = self.read(depth+1)
                else:
                    result.append(self.read(depth+1))
                self.skip()
                if self.take(end):
                    return result
                if not self.take(','):
                    raise Bad()
        for name, value in (('true', True), ('false', False), ('null', None)):
            if self.text.startswith(name, self.pos):
                self.pos += len(name)
                return value
        return self.number()


def loads(raw):
    r = Reader(raw)
    obj = r.read()
    r.skip()
    if r.pos != r.end or type(obj) is not dict:
        raise Bad()
    return obj
