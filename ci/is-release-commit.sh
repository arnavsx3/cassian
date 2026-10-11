#!/usr/bin/env bash
set -euo pipefail

# Only Jenkins's own snapshot-only commit can skip CI. Mixed changes run CI.
[[ "$(git rev-list --parents -n 1 HEAD | wc -w)" -eq 2 ]] || exit 1
[[ "$(git log -1 --format=%ae)" == 'jenkins@localhost' ]] || exit 1
[[ "$(git show HEAD:deploy/release/SOURCE_COMMIT 2>/dev/null)" == "$(git rev-parse HEAD^)" ]] || exit 1
changed=$(git diff-tree --no-commit-id --name-only -r HEAD)
[[ -n "$changed" ]] || exit 1
while IFS= read -r path; do
    [[ "$path" == deploy/release/* ]] || exit 1
done <<< "$changed"
