#!/usr/bin/env bash
set -euo pipefail
# Work in a clean copy so local backends/account inputs cannot affect PR checks.
root=$(git rev-parse --show-toplevel)
working=$(mktemp -d)
trap 'rm -rf "$working"' EXIT
export TF_PLUGIN_CACHE_DIR="${TF_PLUGIN_CACHE_DIR:-${XDG_CACHE_HOME:-$HOME/.cache}/cassian/terraform/providers}"
mkdir -p "$TF_PLUGIN_CACHE_DIR"
terraform fmt -check -recursive "$root/infra/terraform"
for name in bootstrap foundation runtime; do
    source_dir="$root/infra/terraform/environments/demo/$name"
    [[ "$name" != bootstrap ]] || source_dir="$root/infra/terraform/bootstrap"
    target="$working/$name"
    mkdir -p "$target"
    for file in "$source_dir"/*.tf; do
        git check-ignore -q "$file" && continue
        cp "$file" "$target/"
    done
    cp "$source_dir/.terraform.lock.hcl" "$target/"
    cp -R "$source_dir/tests" "$target/"
    terraform -chdir="$target" init -backend=false -input=false -lockfile=readonly
    terraform -chdir="$target" validate
    terraform -chdir="$target" test
done
