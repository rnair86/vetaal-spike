"""Python chunker for Job 5, following the Job 4 rules (chunker-fixtures, Q1-Q20)."""
import re
import tree_sitter_python as TP
from tree_sitter import Language, Parser

from .chunk_common import (attach_up, banner_lines, leftovers, maybe_split, nfc, to_tuples)

P = Parser(Language(TP.language()))
COMMENT = re.compile(r'^\s*#')
IMPORTS = {'import_statement', 'import_from_statement', 'future_import_statement'}


def _inner(n):
    """decorated_definition -> its function/class; else n."""
    if n.type == 'decorated_definition':
        d = n.child_by_field_name('definition')
        return d if d is not None else n
    return n


def _name(src, n):
    x = n.child_by_field_name('name')
    return src[x.start_byte:x.end_byte].decode('utf-8', 'replace') if x is not None else None


def _elide(src, a, z, line_start, repls):
    """Whole lines a..z of src with byte ranges replaced. Returns (text, source line per text line)."""
    begin = line_start[a - 1]; end = line_start[z] - 1 if z < len(line_start) else len(src)
    out = []; pos = begin
    for s, e, r in sorted(repls):
        out.append(src[pos:s]); out.append(r); pos = e
    out.append(src[pos:end])
    # source line of each output line
    linenos = []; cur = a; pos = begin
    pieces = []
    for s, e, r in sorted(repls):
        pieces.append((src[pos:s], True)); pieces.append((r, False, src[s:e].count(b'\n'))); pos = e
    pieces.append((src[pos:end], True))
    linenos.append(cur)
    for p in pieces:
        if p[1] is True:
            for _ in range(p[0].count(b'\n')):
                cur += 1; linenos.append(cur)
        else:
            cur += p[2]
    text = b''.join(out).decode('utf-8', 'replace')
    return text, linenos[:text.count('\n') + 1]


class _Ctx:
    def __init__(self, src):
        self.src = src
        self.lines = src.decode('utf-8', 'replace').split('\n')
        self.line_start = [0]
        for i, ch in enumerate(src):
            if ch == 10:
                self.line_start.append(i + 1)
        self.banner = banner_lines(self.lines, COMMENT)
        self.chunks = []

    def whole(self, a, z):
        return '\n'.join(self.lines[a - 1:z])


def _definition(cx, node, prefix, in_class):
    """Chunk a function/class definition (node may be decorated_definition). Returns (a, z)."""
    d = _inner(node)
    nm = _name(cx.src, d)
    if nm is None:
        return None
    sym = nfc(prefix + nm)
    a = attach_up(cx.lines, node.start_point[0] + 1, COMMENT, cx.banner)
    z = node.end_point[0] + 1
    def_line = d.start_point[0] + 1
    if d.type == 'class_definition':
        repls = []
        body = d.child_by_field_name('body')
        if body is not None:
            for m in body.named_children:
                mi = _inner(m)
                if mi.type in ('function_definition', 'class_definition'):
                    r = _definition(cx, m, sym + '::', True)
                    if r is None:
                        continue
                    mb = mi.child_by_field_name('body')
                    if mb is not None:
                        repls.append((mb.start_byte, mb.end_byte, b'...'))
        if repls:
            text, linenos = _elide(cx.src, a, z, cx.line_start, repls)
            ch = {'symbol': sym, 'kind': 'class', 'start_line': a, 'end_line': z, 'def_line': def_line,
                  'raw_code': text, 'elided': True}
            cx.chunks.extend(maybe_split(ch, linenos))
        else:
            cx.chunks.extend(maybe_split({'symbol': sym, 'kind': 'class', 'start_line': a, 'end_line': z,
                                          'def_line': def_line, 'raw_code': cx.whole(a, z), 'elided': False}))
    else:
        cx.chunks.extend(maybe_split({'symbol': sym, 'kind': 'method' if in_class else 'function',
                                      'start_line': a, 'end_line': z, 'def_line': def_line,
                                      'raw_code': cx.whole(a, z), 'elided': False}))
    return a, z


def chunk_dicts(src):
    if src.startswith(b'\xef\xbb\xbf'):
        src = src[3:]
    src = src.replace(b'\r\n', b'\n')
    if src.endswith(b'\n'):
        body = src
    else:
        body = src
    cx = _Ctx(src)
    if cx.lines and cx.lines[-1] == '':
        cx.lines = cx.lines[:-1]
    tree = P.parse(src)
    covered, imports, errors, consts = set(), set(), set(), []

    def top(nodes):
        for n in nodes:
            t = _inner(n).type
            if t in ('function_definition', 'class_definition'):
                r = _definition(cx, n, '', False)
                if r:
                    covered.update(range(r[0], r[1] + 1))
            elif n.type in IMPORTS:
                imports.update(range(n.start_point[0] + 1, n.end_point[0] + 2))
            elif n.type == 'ERROR':
                errors.update(range(n.start_point[0] + 1, n.end_point[0] + 2))
                top(n.children)
            elif n.type == 'expression_statement' and n.end_point[0] - n.start_point[0] + 1 > 10:
                a0 = n.named_children[0] if n.named_children else None
                if a0 is not None and a0.type == 'assignment':
                    left = a0.child_by_field_name('left')
                    nm = cx.src[left.start_byte:left.end_byte].decode('utf-8', 'replace')
                    consts.append((n.start_point[0] + 1, n.end_point[0] + 1, nm))
            elif n.has_error:
                errors.update(range(n.start_point[0] + 1, n.end_point[0] + 2))
    top(tree.root_node.children)
    errors = {l for l in errors if l <= len(cx.lines)}
    imports = {l for l in imports if l <= len(cx.lines)}
    cx.chunks.extend(leftovers(cx.lines, covered, imports, cx.banner, errors, COMMENT, consts))
    return sorted(cx.chunks, key=lambda c: (c['start_line'], c['end_line']))


def chunks(src):
    return to_tuples(chunk_dicts(src))
