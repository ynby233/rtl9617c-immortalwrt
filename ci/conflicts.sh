set -eu
repo=$(mktemp -d)
git init -q --bare "$repo"
git -C "$repo" fetch -q --no-tags --filter=blob:none "https://github.com/$GITHUB_REPOSITORY.git" "$1" "$2"
git -C "$repo" merge-tree --write-tree --name-only "$1" "$2" | tee -a "$GITHUB_STEP_SUMMARY"
