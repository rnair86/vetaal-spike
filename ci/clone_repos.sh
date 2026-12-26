#!/usr/bin/env bash
# Clone the evaluation repos at their pinned commits: clone_repos.sh DEST NAME [NAME...]
set -euo pipefail
dest=$1; shift
declare -A URL=( [ripgrep]=https://github.com/BurntSushi/ripgrep [tokio]=https://github.com/tokio-rs/tokio [hono]=https://github.com/honojs/hono [pytest]=https://github.com/pytest-dev/pytest )
declare -A SHA=( [ripgrep]=496a9db8afade4e21334133af92fabff15f7cf4e [tokio]=5b726c6fd0b058af3664fbbfd5fa20a75ebb73be [hono]=e5918fd32b515eae9fdc6660b2213e301ff51aaf [pytest]=b252dc21da10c669486b2ace7b052a6b049b7e4b )
mkdir -p "$dest"
for name in "$@"; do
  git init -q "$dest/$name"
  git -C "$dest/$name" fetch -q --depth 1 "${URL[$name]}" "${SHA[$name]}"
  git -C "$dest/$name" checkout -q FETCH_HEAD
  test "$(git -C "$dest/$name" rev-parse HEAD)" = "${SHA[$name]}"
  echo "$name $(git -C "$dest/$name" rev-parse HEAD)"
done
