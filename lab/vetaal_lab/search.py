"""Search a lab index: FTS5 only (the prototype) or FTS5 + vectors fused with RRF."""
import json, sqlite3, time, urllib.request

from .lexical import W, match_expr

DOC_PREFIX = 'search_document: '
QUERY_PREFIX = 'search_query: '


def doc_text(path, sym, text):
    """Design 5.2: structural context before the raw code, with the model's document prefix."""
    return f"{DOC_PREFIX}File: {path} | Symbol: {sym or ''}\n{text}"


def ollama_embed(host, model, inputs, timeout=600):
    req = urllib.request.Request(host.rstrip('/') + '/api/embed', method='POST',
                                 data=json.dumps({'model': model, 'input': inputs}).encode(),
                                 headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


class Index:
    def __init__(self, db, vectors=False):
        self.c = sqlite3.connect(db, check_same_thread=False)
        self.meta = {k: json.loads(v) for k, v in self.c.execute('select k,v from meta')}
        self.ids = self.mat = None
        if vectors:
            import numpy as np
            rows = self.c.execute('select id, v from emb order by id').fetchall()
            self.ids = np.array([r[0] for r in rows], dtype=np.int64)
            m = np.frombuffer(b''.join(r[1] for r in rows), dtype=np.float32).reshape(len(rows), -1)
            n = np.linalg.norm(m, axis=1, keepdims=True); n[n == 0] = 1
            self.mat = m / n

    def fts(self, question, qtype, limit):
        m = match_expr(question, qtype)
        if not m:
            return []
        return [r[0] for r in self.c.execute(
            f"select ch.id from f join ch on ch.id=f.rowid where f match ? order by bm25(f,{W[0]},{W[1]},{W[2]}) limit ?",
            (m, limit))]

    def knn(self, qvec, limit):
        import numpy as np
        q = np.asarray(qvec, dtype=np.float32); q = q / (np.linalg.norm(q) or 1)
        sims = self.mat @ q          # cosine similarity; distance = 1 - sims
        top = np.argsort(-sims, kind='stable')[:limit]
        return [int(self.ids[i]) for i in top]

    def rows(self, ids):
        out = []
        for i in ids:
            out.append(self.c.execute('select id,path,sym,a,z,el,text from ch where id=?', (i,)).fetchone())
        return out


def rrf(lists, k=60):
    score = {}; first = {}
    for li, ids in enumerate(lists):
        for r, i in enumerate(ids, 1):
            score[i] = score.get(i, 0.0) + 1.0 / (k + r)
            first.setdefault(i, (li, r))
    return sorted(score, key=lambda i: (-score[i], first[i][1], first[i][0]))
