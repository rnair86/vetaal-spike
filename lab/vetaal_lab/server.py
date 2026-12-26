"""Minimal MCP stdio server over a lab index, for the vetaal-eval harness.

python -m vetaal_lab.server --db INDEX.db --mode fts|hybrid [--host URL] [--model M]

One tool, `search` {query, k, type}. `type` is the question type; it only picks the
prototype's FTS5 query rule (symbol: the backticked name as one phrase; else ORed terms),
the way an agent would pick symbol_search for a "where is X defined" question.
mode fts: top k by BM25 (the prototype). mode hybrid: BM25 top 30 + cosine top 30 over
nomic-embed-text vectors, fused with RRF k=60, top k. Per-call details go to stderr."""
import argparse, json, sys, time

from .search import Index, QUERY_PREFIX, ollama_embed, rrf

TOOL = {"name": "search", "description": "Search the indexed repository.",
        "inputSchema": {"type": "object", "properties": {"query": {"type": "string"}, "k": {"type": "integer"},
                                                         "type": {"type": "string"}}, "required": ["query"]},
        "annotations": {"readOnlyHint": True}}


def send(m):
    sys.stdout.write(json.dumps(m) + "\n"); sys.stdout.flush()


def fmt(rows):
    out = []
    for n, (i, path, sym, a, z, el, text) in enumerate(rows, 1):
        out.append(f"### [{n}] {path}:{a}-{z}" + (f" {sym}" if sym else "") + "\n" + text)
    return "\n".join(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--db', required=True); ap.add_argument('--mode', choices=['fts', 'hybrid'], default='fts')
    ap.add_argument('--host', default='http://localhost:11434'); ap.add_argument('--model', default='nomic-embed-text')
    ap.add_argument('--depth', type=int, default=30); ap.add_argument('--rrf-k', type=int, default=60)
    a = ap.parse_args()
    idx = Index(a.db, vectors=(a.mode == 'hybrid'))
    for line in sys.stdin:
        if not line.strip():
            continue
        msg = json.loads(line); meth = msg.get('method')
        if meth == 'initialize':
            send({"jsonrpc": "2.0", "id": msg["id"], "result": {
                "protocolVersion": msg["params"]["protocolVersion"], "capabilities": {"tools": {}},
                "serverInfo": {"name": f"vetaal-lab-{a.mode}", "version": "0.1.0"}}})
        elif meth == 'tools/list':
            send({"jsonrpc": "2.0", "id": msg["id"], "result": {"tools": [TOOL]}})
        elif meth == 'tools/call':
            args = msg['params'].get('arguments', {})
            q = args.get('query', ''); k = int(args.get('k', 10)); qt = args.get('type', '')
            t0 = time.perf_counter(); info = {'query': q, 'type': qt, 'mode': a.mode}
            try:
                if a.mode == 'fts':
                    ids = idx.fts(q, qt, k)
                else:
                    lex = idx.fts(q, qt, a.depth)
                    t1 = time.perf_counter()
                    r = ollama_embed(a.host, a.model, [QUERY_PREFIX + q], timeout=60)
                    info['embed_ms'] = round((time.perf_counter() - t1) * 1000, 1)
                    sem = idx.knn(r['embeddings'][0], a.depth)
                    ids = rrf([lex, sem], a.rrf_k)[:k]
                    info.update(lex_ids=lex[:k], sem_ids=sem[:k], fused=ids)
                text = fmt(idx.rows(ids)) or "no results"
                info['ms'] = round((time.perf_counter() - t0) * 1000, 1)
                print(json.dumps(info), file=sys.stderr, flush=True)
                send({"jsonrpc": "2.0", "id": msg["id"], "result": {"content": [{"type": "text", "text": text}]}})
            except Exception as e:
                print(json.dumps({**info, 'error': repr(e)}), file=sys.stderr, flush=True)
                send({"jsonrpc": "2.0", "id": msg["id"], "result": {"isError": True,
                      "content": [{"type": "text", "text": f"error: {e}"}]}})
        elif meth == 'ping':
            send({"jsonrpc": "2.0", "id": msg["id"], "result": {}})
        elif 'id' in msg:
            send({"jsonrpc": "2.0", "id": msg["id"], "error": {"code": -32601, "message": "method not found"}})


if __name__ == '__main__':
    main()
