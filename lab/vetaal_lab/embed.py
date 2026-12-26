"""Embed every chunk of a lab index with Ollama (nomic-embed-text by default).

python -m vetaal_lab.embed INDEX.db --host http://localhost:11434 [--model nomic-embed-text] [--batch 16]
Writes table emb(id, v float32 blob) and meta 'embed' (time, model, dims, prompt tokens)."""
import argparse, json, sqlite3, struct, sys, time

from .search import doc_text, ollama_embed


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('db'); ap.add_argument('--host', default='http://localhost:11434')
    ap.add_argument('--model', default='nomic-embed-text'); ap.add_argument('--batch', type=int, default=16)
    ap.add_argument('--limit', type=int, default=0, help='embed only the first N chunks (throughput test)')
    a = ap.parse_args()
    c = sqlite3.connect(a.db)
    c.execute('create table if not exists emb(id integer primary key, v blob)')
    rows = c.execute('select id,path,sym,text from ch where id not in (select id from emb) order by id').fetchall()
    if a.limit:
        rows = rows[:a.limit]
    t = time.time(); n = 0; ptoks = 0; dims = None; slow = []
    for s in range(0, len(rows), a.batch):
        part = rows[s:s + a.batch]
        t1 = time.time()
        r = ollama_embed(a.host, a.model, [doc_text(p, sym, x) for _, p, sym, x in part])
        dt = time.time() - t1
        ptoks += r.get('prompt_eval_count', 0)
        for (i, *_), v in zip(part, r['embeddings']):
            dims = len(v)
            c.execute('insert into emb values(?,?)', (i, struct.pack(f'{len(v)}f', *v)))
        c.commit(); n += len(part)
        if n % (a.batch * 50) == 0 or n == len(rows):
            print(f'{n}/{len(rows)} {time.time()-t:.0f}s', file=sys.stderr, flush=True)
    info = {'model': a.model, 'dims': dims, 'chunks': n, 'embed_s': round(time.time() - t, 1),
            'prompt_eval_count': ptoks, 'batch': a.batch, 'doc_prefix': 'search_document: ',
            'template': 'File: {path} | Symbol: {symbol}\\n{code}'}
    c.execute("insert or replace into meta values('embed',?)", (json.dumps(info),)); c.commit()
    print(json.dumps(info))


if __name__ == '__main__':
    main()
