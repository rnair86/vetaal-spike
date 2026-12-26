#!/usr/bin/env bash
# Clone the evaluation repos at their pinned commits: clone_repos.sh DEST NAME [NAME...]
set -euo pipefail
dest=$1; shift
declare -A URL=( [ripgrep]=https://github.com/BurntSushi/ripgrep [tokio]=https://github.com/tokio-rs/tokio [rust-analyzer]=https://github.com/rust-lang/rust-analyzer )
declare -A SHA=( [ripgrep]=496a9db8afade4e21334133af92fabff15f7cf4e [tokio]=5b726c6fd0b058af3664fbbfd5fa20a75ebb73be [rust-analyzer]=7a25ec2e3a7927483fe7a61937c6dbc4c47ed87c )
mkdir -p "$dest"
for name in "$@"; do
  git init -q "$dest/$name"
  git -C "$dest/$name" fetch -q --depth 1 "${URL[$name]}" "${SHA[$name]}"
  git -C "$dest/$name" checkout -q FETCH_HEAD
  test "$(git -C "$dest/$name" rev-parse HEAD)" = "${SHA[$name]}"
  echo "$name $(git -C "$dest/$name" rev-parse HEAD)"
done
