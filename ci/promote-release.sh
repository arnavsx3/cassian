#!/usr/bin/env bash
set -euo pipefail

# Publish the tested chart snapshot alongside source on main.
: "${SOURCE_COMMIT:?}"
: "${HELM_VALUES_FILE:?}"
: "${API_REPOSITORY:?}"
: "${WORKER_REPOSITORY:?}"
: "${API_DIGEST:?}"
: "${WORKER_DIGEST:?}"

[[ "$SOURCE_COMMIT" == "$(git rev-parse HEAD)" ]]
[[ "$API_DIGEST" =~ ^sha256:[a-f0-9]{64}$ ]]
[[ "$WORKER_DIGEST" =~ ^sha256:[a-f0-9]{64}$ ]]
[[ "$API_REPOSITORY" =~ ^[a-zA-Z0-9./:_-]+$ ]]
[[ "$WORKER_REPOSITORY" =~ ^[a-zA-Z0-9./:_-]+$ ]]
test -f "$HELM_VALUES_FILE"

release_dir=$(mktemp -d)
trap 'rm -rf "$release_dir"' EXIT
remote_url=$(git remote get-url origin)
git init --quiet "$release_dir"
git -C "$release_dir" remote add origin "$remote_url"
git -C "$release_dir" fetch --quiet origin refs/heads/main
git -C "$release_dir" checkout --quiet -b main FETCH_HEAD
if [[ "$(git -C "$release_dir" rev-parse HEAD)" != "$SOURCE_COMMIT" ]]; then
    echo 'main advanced during this build; a build of the newer source must publish the release.' >&2
    exit 1
fi

chart_dir="$release_dir/deploy/release/chart"
rm -rf "$chart_dir"
mkdir -p "$chart_dir"
cp -R charts/cassian/. "$chart_dir/"
cp "$HELM_VALUES_FILE" "$chart_dir/values-environment.yaml"
cat > "$chart_dir/values-release.yaml" <<EOF
api:
  image:
    repository: $API_REPOSITORY
    digest: $API_DIGEST
controller:
  image:
    repository: $API_REPOSITORY
    digest: $API_DIGEST
kubernetes:
  workerImage: $WORKER_REPOSITORY@$WORKER_DIGEST
EOF
printf '%s\n' "$SOURCE_COMMIT" > "$release_dir/deploy/release/SOURCE_COMMIT"

helm lint "$chart_dir" \
    --values "$chart_dir/values-production.yaml" \
    --values "$chart_dir/values-environment.yaml" \
    --values "$chart_dir/values-release.yaml"
helm template cassian "$chart_dir" --namespace cassian \
    --values "$chart_dir/values-production.yaml" \
    --values "$chart_dir/values-environment.yaml" \
    --values "$chart_dir/values-release.yaml" > /dev/null

git -C "$release_dir" add --all -- deploy/release
if git -C "$release_dir" diff --cached --quiet; then
    echo 'Release already published.'
    exit 0
fi
git -C "$release_dir" -c user.name='Cassian Jenkins' -c user.email='jenkins@localhost' \
    commit --quiet -m "Deploy Cassian $SOURCE_COMMIT"
git -C "$release_dir" push origin HEAD:refs/heads/main
