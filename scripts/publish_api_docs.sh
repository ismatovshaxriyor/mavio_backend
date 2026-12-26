#!/usr/bin/env bash
# Publish docs/api/ at HEAD as the whole tree of the local orphan branch `api-docs`.
# Uses git plumbing only: the working tree, index and current branch are never touched.
set -euo pipefail

BRANCH=api-docs
REF="refs/heads/$BRANCH"
REMOTE_REF="refs/remotes/origin/$BRANCH"

die() {
    echo "error: $*" >&2
    exit 1
}

push=false
for arg in "$@"; do
    case "$arg" in
        --push) push=true ;;
        *) die "usage: $0 [--push]" ;;
    esac
done

root=$(git rev-parse --show-toplevel)
cd "$root"

if git worktree list --porcelain | grep -qx "branch $REF"; then
    die "$BRANCH is checked out; switch away from it first"
fi
[ -z "$(git status --porcelain --untracked-files=all -- docs/api)" ] ||
    die "docs/api has uncommitted changes; commit them first"
tree=$(git rev-parse --verify --quiet 'HEAD:docs/api') || die "HEAD has no docs/api directory"

local_head=$(git rev-parse --verify --quiet "$REF" || true)
remote_head=$(git rev-parse --verify --quiet "$REMOTE_REF" || true)
parent=$local_head
# Build on the fetched remote branch when it is ahead of (or replaces a missing) local one.
if [ -n "$remote_head" ]; then
    if [ -z "$local_head" ] || git merge-base --is-ancestor "$local_head" "$remote_head"; then
        parent=$remote_head
    fi
fi

if [ -n "$parent" ] && [ "$(git rev-parse "$parent^{tree}")" = "$tree" ]; then
    echo "$BRANCH is already up to date"
    head=$parent
else
    message="docs(api): publish from $(git rev-parse --short HEAD)"
    if [ -n "$parent" ]; then
        head=$(git commit-tree "$tree" -p "$parent" -m "$message")
    else
        head=$(git commit-tree "$tree" -m "$message")
    fi
    git update-ref "$REF" "$head" "$local_head"
    echo "$BRANCH updated to $(git rev-parse --short "$head")"
fi

if "$push"; then
    git push origin "$head:$REF"
fi
