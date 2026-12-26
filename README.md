# vetaal-spike

Cross-platform check of the Vetaal storage spike (`src/bin/knn.rs`) on Windows, macOS and Linux with GitHub Actions.

Changes from the original spike:
- The database path uses `std::env::temp_dir()` instead of `/tmp` (`knn.rs`, `phase1.rs`).
- `knn` exits non-zero unless the contentless FTS5 delete affects exactly 1 row and the `IN` subquery returns every correct top-30 result for each prefix.
- `sqlite-vec` stays pinned at `=0.1.9`; CI builds with `--locked`.

`tokens/` holds the token-estimate comparison (bytes/3.5 vs `o200k_base`) for C#, TypeScript, Python and Go.
