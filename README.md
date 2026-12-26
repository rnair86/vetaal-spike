# vetaal-spike: job3-eval branch

Vetaal Job 3: run pleme-codesearch, semantic-search-mcp and open-codebase-index through the
vetaal-eval harness alongside a ripgrep baseline, on ripgrep 496a9db, tokio 5b726c6 and
rust-analyzer 7a25ec2. This branch has no history in common with `main`, so the `knn`
workflow does not run here.

- `.github/workflows/job3.yml`: one job per tool, `contents: read`, no secrets, standard
  `ubuntu-latest` runners. Raw output is uploaded as artifacts.
- `ci/STAGE`: `test` (download each model, index ripgrep, one sample call) or `full`.
- `ci/tools.toml`: how the harness calls each tool. `harness/`: vetaal-eval. `questions/`:
  the 30 approved questions.

Workarounds (normal installs fail): ONNX Runtime 1.32.0 from PyPI for pleme-codesearch;
dependencies as of 2025-12-31 for semantic-search-mcp; an Ubuntu 26.04 container (glibc 2.43)
for open-codebase-index's prebuilt native module.
