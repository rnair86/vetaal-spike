"""Build a lab index (SQLite file) for one repo: chunks + FTS5, as in the owner's prototype.

python -m vetaal_lab.build REPO_PATH OUT.db [--langs rust,python,typescript]

File selection, windows for files without a chunker, the FTS5 table and what goes into each
column are the prototype's. --langs picks which tree-sitter chunkers run; rust is the
prototype's own chunker; python and typescript are the Job 5 extensions (Job 4 rules)."""
import argparse, json, math, os, sqlite3, subprocess, sys, time

from .lexical import split


def window_chunks(b):
    l = b.split(b'\n'); cs = []; i = 0
    while True:
        cs.append((None, i + 1, min(i + 80, len(l)), b'\n'.join(l[i:i + 80])[:7000], False))
        if i + 80 >= len(l): break
        i += 65
    return cs


def chunkers(langs):
    m = {}
    if 'rust' in langs:
        from .rust_chunk import chunks as rc
        m['.rs'] = rc
    if 'python' in langs:
        from .py_chunk import chunks as pc
        m['.py'] = pc; m['.pyi'] = pc
    if 'typescript' in langs:
        from .ts_chunk import chunks_ts, chunks_tsx
        m['.ts'] = chunks_ts; m['.mts'] = chunks_ts; m['.cts'] = chunks_ts; m['.tsx'] = chunks_tsx
    return m


def build(repo, out, langs):
    if os.path.exists(out): os.remove(out)
    c = sqlite3.connect(out)
    c.execute("create table meta(k primary key, v)")
    c.execute("create table ch(id integer primary key,path,sym,a int,z int,tok int,el int,lang,text)")
    c.execute("""create virtual table f using fts5(rel_path,symbol_name,tokenized_code,content='',contentless_delete=1,tokenize="unicode61 remove_diacritics 2 tokenchars '_'")""")
    cm = chunkers(langs)
    t = time.time(); per_lang = {}; files = 0; errors = []
    for p in subprocess.check_output(['git', '-C', repo, 'ls-files'], text=True).split('\n'):
        fp = f'{repo}/{p}'
        if not p or not os.path.isfile(fp) or os.path.getsize(fp) > 512 * 1024 or p.endswith('.lock') or p.endswith('package-lock.json'): continue
        b = open(fp, 'rb').read()
        if b'\0' in b[:8192]: continue
        b = b.replace(b'\r\n', b'\n')
        ext = os.path.splitext(p)[1]
        fn = cm.get(ext)
        lang = ext.lstrip('.') if fn else 'window'
        try:
            cs = fn(b) if fn else window_chunks(b)
        except Exception as e:  # a chunker bug must not silently drop a file: fall back, record it
            errors.append({'path': p, 'error': repr(e)[:300]}); cs = window_chunks(b); lang = 'window'
        files += 1
        for s, a, z, x, el in cs:
            x = x.decode('utf8', 'replace')
            i = c.execute("insert into ch(path,sym,a,z,tok,el,lang,text) values(?,?,?,?,?,?,?,?)",
                          (p, s, a, z, math.ceil(len(x.encode()) / 3.5), el, lang, x)).lastrowid
            c.execute("insert into f(rowid,rel_path,symbol_name,tokenized_code) values(?,?,?,?)",
                      (i, p + ' ' + split(p), (s or '') + ' ' + split(s or ''), x + ' ' + split(x)))
            per_lang[lang] = per_lang.get(lang, 0) + 1
    secs = time.time() - t
    head = subprocess.check_output(['git', '-C', repo, 'rev-parse', 'HEAD'], text=True).strip()
    info = {'repo': repo, 'commit': head, 'files': files, 'chunks': sum(per_lang.values()),
            'chunks_by_lang': per_lang, 'lexical_index_s': round(secs, 2), 'langs': sorted(langs),
            'chunker_errors': errors}
    c.execute("insert into meta values('build',?)", (json.dumps(info),))
    c.commit(); c.close()
    return info


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('repo'); ap.add_argument('out')
    ap.add_argument('--langs', default='rust')
    a = ap.parse_args()
    info = build(a.repo, a.out, set(a.langs.split(',')))
    print(json.dumps(info))
