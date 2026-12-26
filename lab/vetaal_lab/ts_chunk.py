"""TypeScript chunker for Job 5, following the Job 4 rules (chunker-fixtures, Q1-Q20)."""
import re
import tree_sitter_typescript as TT
from tree_sitter import Language, Parser

from .chunk_common import (attach_up, banner_lines, leftovers, maybe_split, nfc, to_tuples)
from .py_chunk import _elide

P_TS = Parser(Language(TT.language_typescript()))
P_TSX = Parser(Language(TT.language_tsx()))
COMMENT = re.compile(r'^\s*(//|/\*|\*)')
FUNC_DECL = {'function_declaration', 'generator_function_declaration'}
CLASS_DECL = {'class_declaration', 'abstract_class_declaration'}
SIMPLE = {'interface_declaration': 'interface', 'type_alias_declaration': 'type', 'enum_declaration': 'enum'}
FUNC_VALUES = {'arrow_function', 'function_expression', 'generator_function'}
MODULES = {'internal_module', 'module'}


def _txt(src, n):
    return src[n.start_byte:n.end_byte].decode('utf-8', 'replace')


def _def_line(n):
    """First line of the definition itself, after any decorators."""
    for c in n.children:
        if c.type not in ('decorator', 'comment'):
            if c.type in CLASS_DECL:
                return _def_line(c)
            return c.start_point[0] + 1
    return n.start_point[0] + 1


def _fn_declarator(n):
    """lexical/variable declaration whose first declarator's value is a function -> (name, value)."""
    for d in n.named_children:
        if d.type == 'variable_declarator':
            v = d.child_by_field_name('value'); nm = d.child_by_field_name('name')
            while v is not None and v.type in ('parenthesized_expression', 'as_expression', 'satisfies_expression') and v.named_children:
                v = v.named_children[0]
            if v is not None and nm is not None and v.type in FUNC_VALUES:
                return nm, v
            return None
    return None


class _Ctx:
    def __init__(self, src):
        self.src = src
        self.lines = src.decode('utf-8', 'replace').split('\n')
        if self.lines and self.lines[-1] == '':
            self.lines = self.lines[:-1]
        self.line_start = [0]
        for i, ch in enumerate(src):
            if ch == 10:
                self.line_start.append(i + 1)
        self.banner = banner_lines(self.lines, COMMENT)
        self.chunks = []

    def whole(self, a, z):
        return '\n'.join(self.lines[a - 1:z])

    def add(self, sym, kind, a, z, def_line, text=None, linenos=None, elided=False):
        ch = {'symbol': nfc(sym), 'kind': kind, 'start_line': a, 'end_line': z, 'def_line': def_line,
              'raw_code': text if text is not None else self.whole(a, z), 'elided': elided}
        self.chunks.extend(maybe_split(ch, linenos))


def _member_body_repl(src, m):
    """Body to elide for a class member with its own chunk, or None if it has no body."""
    if m.type == 'method_definition':
        b = m.child_by_field_name('body')
        return (b.start_byte, b.end_byte, b'{ ... }') if b is not None else None
    if m.type == 'public_field_definition':
        v = m.child_by_field_name('value')
        if v is None or v.type not in FUNC_VALUES:
            return None
        b = v.child_by_field_name('body')
        if b is None:
            return None
        return (b.start_byte, b.end_byte, b'{ ... }' if b.type == 'statement_block' else b'...')
    return None


def _class(cx, outer, decl, prefix=''):
    """outer: export_statement or the class node itself (gives start); decl: class node."""
    nm = decl.child_by_field_name('name')
    if nm is None:
        return None
    sym = prefix + _txt(cx.src, nm)
    a = attach_up(cx.lines, outer.start_point[0] + 1, COMMENT, cx.banner)
    z = outer.end_point[0] + 1
    body = decl.child_by_field_name('body'); repls = []
    if body is not None:
        kids = body.children
        for i, m in enumerate(kids):
            r = _member_body_repl(cx.src, m)
            if r is None:
                continue
            mn = m.child_by_field_name('name')
            if mn is None:
                continue
            # decorators directly before the member are attached (Q7)
            first = m
            j = i - 1
            while j >= 0 and kids[j].type == 'decorator':
                first = kids[j]; j -= 1
            ma = attach_up(cx.lines, first.start_point[0] + 1, COMMENT, cx.banner, floor=decl.start_point[0] + 2)
            mz = m.end_point[0] + 1
            name = _txt(cx.src, mn)
            cx.add(sym + '::' + name, 'method', ma, mz, _def_line(m))
            repls.append(r)
    if repls:
        text, linenos = _elide(cx.src, a, z, cx.line_start, repls)
        cx.add(sym, 'class', a, z, _def_line(outer), text, linenos, True)
    else:
        cx.add(sym, 'class', a, z, _def_line(outer))
    return a, z


def chunk_dicts(src, tsx=False):
    if src.startswith(b'\xef\xbb\xbf'):
        src = src[3:]
    src = src.replace(b'\r\n', b'\n')
    cx = _Ctx(src)
    tree = (P_TSX if tsx else P_TS).parse(src)
    covered, imports, errors, consts = set(), set(), set(), []

    def span(outer):
        return attach_up(cx.lines, outer.start_point[0] + 1, COMMENT, cx.banner), outer.end_point[0] + 1

    def item(outer, decl):
        """Chunk one top-level declaration. Returns (a, z) covered, or None if it is leftover."""
        t = decl.type
        if t in FUNC_DECL:
            nm = decl.child_by_field_name('name')
            if nm is None or decl.child_by_field_name('body') is None:
                return None
            a, z = span(outer); cx.add(_txt(src, nm), 'function', a, z, _def_line(outer)); return a, z
        if t in CLASS_DECL:
            return _class(cx, outer, decl)
        if t in SIMPLE:
            nm = decl.child_by_field_name('name')
            if nm is None:
                return None
            a, z = span(outer); cx.add(_txt(src, nm), SIMPLE[t], a, z, _def_line(outer)); return a, z
        if t in ('lexical_declaration', 'variable_declaration'):
            fd = _fn_declarator(decl)
            if fd:
                a, z = span(outer); cx.add(_txt(src, fd[0]), 'function', a, z, _def_line(outer)); return a, z
            if outer.end_point[0] - outer.start_point[0] + 1 > 10:
                d0 = next((d for d in decl.named_children if d.type == 'variable_declarator'), None)
                nm = d0.child_by_field_name('name') if d0 is not None else None
                if nm is not None:
                    consts.append((outer.start_point[0] + 1, outer.end_point[0] + 1, _txt(src, nm)))
            return None
        if t == 'ambient_declaration':
            for c in decl.named_children:
                r = item(outer, c)
                if r:
                    return r
            return None
        return None

    def module(n):
        """namespace / declare module: index what's inside; open/close lines get no chunk (Q19)."""
        body = n.child_by_field_name('body')
        if body is None:
            return
        nm = n.child_by_field_name('name')
        # docs attached to the module are kept as a block named after it (Q19)
        s = n.start_point[0] + 1; a = attach_up(cx.lines, s, COMMENT, cx.banner)
        if a < s and nm is not None:
            cx.add(_txt(src, nm), 'block', a, s - 1, None)
        for l in range(a, body.start_point[0] + 2):
            covered.add(l)
        covered.add(body.end_point[0] + 1)
        top(body.children)

    def top(nodes):
        for n in nodes:
            t = n.type
            if t == 'import_statement':
                imports.update(range(n.start_point[0] + 1, n.end_point[0] + 2)); continue
            if t == 'ERROR':
                errors.update(range(n.start_point[0] + 1, n.end_point[0] + 2)); top(n.children); continue
            decl = n
            if t == 'export_statement':
                d = n.child_by_field_name('declaration')
                if d is None:
                    d = next((c for c in n.named_children if c.type in FUNC_DECL | CLASS_DECL), None)
                decl = d if d is not None else n
            if decl.type in MODULES:
                module(decl); continue
            if decl.type == 'expression_statement' and decl.named_children and decl.named_children[0].type in MODULES:
                module(decl.named_children[0]); continue
            r = item(n, decl) if decl is not n or t != 'export_statement' else None
            if r:
                covered.update(range(r[0], r[1] + 1))
            elif n.has_error:
                errors.update(range(n.start_point[0] + 1, n.end_point[0] + 2))
    top(tree.root_node.children)
    errors = {l for l in errors if l <= len(cx.lines)}
    cx.chunks.extend(leftovers(cx.lines, covered, imports, cx.banner, errors, COMMENT, consts))
    return sorted(cx.chunks, key=lambda c: (c['start_line'], c['end_line']))


def chunk_dicts_ts(src):
    return chunk_dicts(src, False)


def chunks_ts(src):
    return to_tuples(chunk_dicts(src, False))


def chunks_tsx(src):
    return to_tuples(chunk_dicts(src, True))
