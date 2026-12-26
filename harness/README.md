# vetaal-eval: evaluation harness for code search tools

Job 2 of the Vetaal brief. A small command-line runner, separate from Vetaal itself, that
scores any search tool on a question set and reports, by question type:

- Hit@10 (the main number), Recall@10 and mean reciprocal rank (MRR@10), under the hit rule
  below, plus file-level and any-overlap Hit@10 as diagnostics
- tokens returned, counted with one tokenizer for every tool (o200k_base)
- p50 and p95 latency per search call

It ships with a ripgrep baseline and adapters for MCP servers over stdio and for any
command-line tool.

## Requirements and quick start

- Python 3.11 or newer (uses the standard `tomllib`)
- `pip install -r requirements.txt` (only `tiktoken`)
- `rg` on PATH for the baseline (tested with ripgrep 14.1.0)

```sh
cd harness
python3 -m vetaal_eval validate examples/smoke_ripgrep_questions.toml
python3 -m vetaal_eval terms "Where are auth headers parsed?"     # show the rg patterns
python3 -m vetaal_eval run --questions examples/smoke_ripgrep_questions.toml \
    --repo ripgrep=/path/to/ripgrep --repeat 5 --warmup 1 --out results/my-run
python3 -m unittest discover -s tests -t .                          # the test suite
```

`run` options: `--tools FILE --tool NAME` picks a tool from a config file (without them, the
built-in ripgrep baseline runs); `--repo NAME=PATH` (repeatable) points at checkouts;
`--k` (default 10); `--repeat N` measured calls per question; `--warmup N` unmeasured calls
first; `--types symbol,keyword`; `--allow-commit-mismatch`.

## Question file format

TOML or JSON with the same keys. This is the format the Job 1 questions should be filled into.

```toml
version = 1

[repos.ripgrep]
commit = "496a9db"           # the run stops if the checkout's HEAD doesn't start with this
# path = "../checkouts/ripgrep"   optional; relative to this file. --repo overrides it.

[[questions]]
id = "rg-sym-01"             # unique
type = "symbol"              # symbol | keyword | conceptual
repo = "ripgrep"
query = "Where is `Searcher::search_path` defined?"   # the text every tool receives
match = "all"                # optional. all (default): recall counts each expected item.
                             #           any: one of the expected items is enough.
notes = "optional, ignored by scoring"
  [[questions.expected]]
  path = "crates/searcher/src/searcher/mod.rs"   # required, repo-relative, forward slashes
  symbol = "Searcher::search_path"               # optional
  lines = [658, 672]                             # optional, inclusive, 1-based
```

The same question in JSON:

```json
{"version": 1,
 "repos": {"ripgrep": {"commit": "496a9db"}},
 "questions": [{"id": "rg-sym-01", "type": "symbol", "repo": "ripgrep",
   "query": "Where is `Searcher::search_path` defined?",
   "expected": [{"path": "crates/searcher/src/searcher/mod.rs",
                 "symbol": "Searcher::search_path", "lines": [658, 672]}]}]}
```

An expected item can also be a bare path string: `expected = ["src/lib.rs"]`.

The spelling used by the Job 1 draft (`vetaal/job1/questions/SCHEMA.md`) is read as is:
`question` for `query`, `note` for `notes`, and `start_line`/`end_line` for `lines`. A top-level
`"match": "any"` (or `"all"`) sets the default for questions that don't give their own. Job 1's
schema says a result counts if it overlaps any expected item, so that file needs
`"match": "any"` at the top; without it the harness defaults to `all`.

Notes for whoever fills it in:
- Give `lines` for each expected symbol whenever you can (the definition's whole span).
  Span-level scoring is exact with lines; without them it falls back to symbol names.
- Use `match = "any"` when several places are each a correct answer (a trait and its impl,
  or the same feature in two crates). Use `all` when the answer needs every item.
- Put code identifiers in backticks in `query`. The ripgrep baseline treats backticked text
  as exact, case-sensitive code terms (see below); other tools just see the text.
- `validate` checks the file: unique ids, known types, relative paths, `start <= end`,
  and no unknown keys (so typos like `line =` fail loudly).

## Tools and adapters

Tools are defined in a TOML file; see `examples/tools.example.toml`. Templates available in
commands and arguments: `{query} {repo} {repo_path} {k} {id} {type}`. A value that is exactly
`"{k}"` is sent as a number.

| Adapter | What it does |
|---|---|
| `ripgrep` | The built-in baseline, described below. |
| `mcp_stdio` | Starts an MCP server (`command`), runs `initialize`, then calls one `tool` with `arguments` per question. One server per repo, reused across questions. Answers the server's `roots/list` with the repo being searched, `ping` with `{}`, and anything else with error -32601. Server stderr goes to `mcp-<repo>.stderr.log` in the output folder. A server that dies is restarted for the next question. |
| `command` | Runs any command once per question and reads its stdout. |

`mcp_stdio` and `command` read results through a `[result]` mapping:
- `format = "json"`: `items` is a dot path to the result list (in `structuredContent` if the
  server sends it, else in the first text block); `path`, `start_line`, `end_line`, `symbol`,
  `text` name each item's fields. Absolute or `file://` paths under the repo are made relative.
- `format = "regex"`: one hit per output line matching `pattern`, with named groups `path`,
  `line` (or `start_line`/`end_line`) and `symbol`. Consecutive lines for the same file merge
  into one hit, like grep output.

The MCP client requests protocol version 2025-06-18 and records the version the server answers
with, its `serverInfo`, and start-up time (process start to the `initialize` response).

## What is measured, exactly

- **Result and rank.** A result is one item in the tool's ranked list. Every item counts toward
  rank, so three chunks from one file take ranks 1, 2 and 3. That is what an agent sees.
- **A result's lines.** Its `start_line`..`end_line` range plus any individual lines it lists
  (grep output lists matched lines only). Each line counts once.
- **Hit (main rule, set by the owner on 2026-12-26).** A result is a hit for an accepted item when it
  is in the item's file and either (a) at least half of its lines fall inside the item's line
  range, or (b) it contains every line of the item and is 100 lines or shorter. A result with
  no line numbers is never a hit. Each item is judged on its own: lines inside two different
  accepted items are not added together.
- **Accepted ranges extend upward over attached docs and attributes** before scoring, for every
  tool (`--no-doc-extension` turns it off; `vetaal_eval/docspan.py`). Rust: `///`, `//!`, `/** */`
  and `#[...]` attributes. TypeScript (.ts/.tsx/.mts/.cts): `/** */` comments and decorators.
  Python: decorators. Other files keep their range. (the owner, 2026-12-26; TS/Python added for Job 5.)
- **Hit@K** (one question, the main number): 1 if any of the top K results is a hit for any
  accepted item, else 0. The `match` field of a question file no longer affects scoring.
- **Recall@K** (one question): the share of accepted items that some top-K result is a hit for.
- **MRR@K.** Per question, 1/r for the rank r ≤ K of the first hit, else 0.
- **Diagnostics.** File Hit@K (a result's path equals an item's path) and Overlap Hit@K (any
  line overlaps an item, the rule used before 2026-12-26). Neither is the main number.
- **Items with no line range** (only made-up test questions have them) fall back to the old span
  rules: symbol last segment equal, else symbol as a whole word in the result text, else a
  file match when the item has neither lines nor symbol.
- Every table reports means over questions.
- **Tokens returned.** o200k_base tokens in everything the tool returned for the question
  (all text content of the MCP result, or all of stdout, or the baseline's output). It is not
  cut to the top K, because the agent receives all of it. Mean and total are reported.
- **Latency.** Wall time of each search call (for MCP, from writing `tools/call` to reading its
  response; server start-up is excluded and recorded separately). With `--repeat N` every
  measured call is a sample. p50 and p95 use the nearest-rank method (sort n samples, take
  number ceil(p/100 × n)), so with 10 samples p95 is the maximum.
- **Errors.** A failed call scores 0 on every measure, and its latency is left out
  of the percentiles. The error count is reported per type.
- Scoring uses the first measured call. If the top K changes between repeats, the per-question
  table says so.

## ripgrep baseline

Choices here change the result, so they are fixed and written down. None of them looks at
expected answers. `mode` picks one of three output shapes (the owner, 2026-12-26):

- **`windows` (default, the main baseline):** each match plus 20 lines either side
  (`context`), clipped to the file; overlapping windows in one file are merged into one result.
- **`lines`:** each matching line is its own result.
- **`grouped` (diagnostic only):** the first baseline: one result per file with up to 20 matching
  lines (`max_lines_per_file`), top 10 files (`max_files`).

**Symbol questions** (type `symbol`, in `windows` and `lines` modes) search for the definition
of the last part of the first backticked name (`Searcher::search_path` → `search_path`) with
`\b(fn|struct|enum|trait|union|type|const|static|mod|class|def|func|interface)\s+NAME\b` or
`macro_rules!\s*NAME\b`. Definitions are ranked: files containing more of the name's other
parts first (for `Type::method`, files that mention `Type`), then paths without a `test`,
`tests`, `benches`, `examples` or `fixtures` folder, then path, then line. If no definition
matches, the keyword rule below is used and `extras.strategy` says so.

**Keyword rule** (every other question, and `grouped` mode;
`python3 -m vetaal_eval terms "..."` shows the result):
1. **Code terms.** Text in backticks is split on anything that is not a letter, digit or `_`.
   Words outside backticks that look like identifiers (contain `_` or a lower-to-upper change)
   are code terms too. Matched case-sensitively as whole words. Parts under 2 characters dropped.
2. **Prose terms.** Every other word of 3+ letters that is not a stop word (`STOP_WORDS` in
   `adapters/ripgrep.py`) is lowercased, lightly stemmed (drop a trailing `ing`, `ed`, `es` or
   `s` while 4+ characters remain) and matched case-insensitively anywhere in a word.
3. All terms go to one `rg --no-config --json -e ... -e ...` call, with rg's default filtering.

**Ranking.**
- `lines`: distinct code terms on the line, distinct terms on the line, distinct terms in its
  file (all descending), then path, then line.
- `windows`: distinct code terms in the window, distinct terms in the window, matches in the
  window (all descending), then path, then start line. Definition windows keep definition order.
- `grouped`: distinct code terms, distinct terms, total matches per file, then path.

**What is returned.** The top 10 results (`max_results`), as text that is token-counted:
windows as a `path:start-end` header followed by numbered lines; lines and grouped results as
`path:line:text`. Lines are cut at 300 characters. `full_output_tokens` records what printing
every matching line would cost.

Known effects: in `windows` mode, prose terms match densely, so merged windows often cover most
of a file; those results are long (many tokens) and rarely have half their lines inside an
accepted item. In `grouped` mode a file's matches are spread across many functions, so File
Hit@10 holds while Hit@10 drops. Conceptual questions that share no words with the code return
nothing or noise. These are the point of a baseline, but the numbers depend on these settings.

## Token counter

Every tool is counted with **o200k_base** (tiktoken 0.14.0), because:
- Section 7 of the design already uses o200k_base as the true count when it checks the
  `ceil(bytes / 3.5)` estimate, so numbers line up with it;
- it is a real tokenizer, so Vetaal is not graded by its own estimate;
- it is the same for every tool, regardless of what a tool reports about itself.

Claude and other models use other tokenizers, so absolute counts differ by model; comparisons
between tools are what matter. tiktoken normally downloads the o200k_base file on first use.
The harness ships it in `vetaal_eval/vendor/` (copied from the tiktoken-rs 0.12.1 crate) and
checks its SHA-256 against the value tiktoken expects (`446a9538…fb1a2d`), so it runs offline.

## Output

Each run writes to `--out`:
- `summary.md`: the tables, run settings, tool version, repos and commits, hardware
- `results.json`: everything, including per-question scores and baseline extras
- `per_question.csv`
- `raw/<question id>.json`: exactly what the tool returned and how it was parsed into hits
- `mcp-<repo>.stderr.log` for MCP tools

## Tests

`python3 -m unittest discover -s tests -t .` (38 tests):
- `test_scoring.py`: Recall@K, reciprocal rank, span rules, percentiles and per-type
  aggregation against examples worked out by hand (the working is in each docstring);
- `test_questions_tokens_terms.py`: TOML/JSON loading and validation errors, known token
  counts, and the question-to-pattern rules;
- `test_end_to_end.py`: the ripgrep baseline on made-up questions over
  `tests/fixtures/sample_repo` with hand-checked rankings; output limits; the MCP adapter
  against a fake stdio server (roots/list, `{k}` as a number, isError, a crashing server,
  a missing binary); the command adapter; the commit check.

## Results so far

See `results/RESULTS.md`.
