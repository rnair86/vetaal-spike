# vetaal-spike, branch job5-eval

Job 5 of the Vetaal evaluation: on identical chunks, does adding nomic-embed-text vectors (through
Ollama, RRF k = 60 over FTS5 top 30 and cosine top 30) improve FTS5 search? Also runs
open-codebase-index 0.41.0 on the same questions.

- `lab/vetaal_lab`: the lab index. Rust chunks use the FTS5 prototype's chunker unchanged; Python
  and TypeScript chunkers follow the Job 4 chunker rules. `build.py` (chunks + FTS5), `embed.py`
  (Ollama vectors), `server.py` (MCP stdio search: `--mode fts` or `--mode hybrid`).
- `harness/`: vetaal-eval (scoring, adapters).
- `questions/`: the approved question sets (ripgrep and tokio from Job 1; hono and pytest for Job 5).
- `ci/STAGE`: line 1 test or full; line 2 repos for the lab; line 3 repos for open-codebase-index.

Every job is read-only and uses no secrets. Embeddings run in a local Ollama container on the runner.
