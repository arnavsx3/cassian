#!/usr/bin/env bash
set -euo pipefail

# The deploy branch holds only the chart and values Argo CD should deploy.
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
release_ref=$(git ls-remote --heads "$remote_url" refs/heads/deploy)

git init --quiet "$release_dir"
git -C "$release_dir" remote add origin "$remote_url"
if [[ -n "$release_ref" ]]; then
    git -C "$release_dir" fetch --quiet origin refs/heads/deploy
    git -C "$release_dir" checkout --quiet -b deploy FETCH_HEAD
else
    git -C "$release_dir" checkout --quiet --orphan deploy
fi

rm -rf "$release_dir/chart"
mkdir -p "$release_dir/chart"
cp -R charts/cassian/. "$release_dir/chart/"
cp "$HELM_VALUES_FILE" "$release_dir/chart/values-environment.yaml"
cat > "$release_dir/chart/values-release.yaml" <<EOF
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
printf '%s\n' "$SOURCE_COMMIT" > "$release_dir/SOURCE_COMMIT"

helm lint "$release_dir/chart" \
    --values "$release_dir/chart/values-production.yaml" \
    --values "$release_dir/chart/values-environment.yaml" \
    --values "$release_dir/chart/values-release.yaml"
helm template cassian "$release_dir/chart" --namespace cassian \
    --values "$release_dir/chart/values-production.yaml" \
    --values "$release_dir/chart/values-environment.yaml" \
    --values "$release_dir/chart/values-release.yaml" > /dev/null

git -C "$release_dir" add --all
if git -C "$release_dir" diff --cached --quiet; then
    echo 'Release already published.'
    exit 0
fi
git -C "$release_dir" -c user.name='Cassian Jenkins' -c user.email='jenkins@localhost' \
    commit --quiet -m "Deploy Cassian $SOURCE_COMMIT"
git -C "$release_dir" push origin HEAD:refs/heads/deploy
