#!/bin/bash
# Installs git hooks that ensure vault files are encrypted:
#   pre-commit: checks staged vault files
#   pre-push:   checks vault files in every commit about to be pushed
#
# credit goes to nick busey from homelabos for this neat little trick
# https://gitlab.com/NickBusey/HomelabOS/-/issues/355

if [ ! -d .git/ ]; then
    echo "Run this from the repository root." >&2
    exit 1
fi

cat <<'EOT' > .git/hooks/pre-commit
#!/bin/sh
# Ensure any vault files are encrypted before allowing a commit.
# Only checks vault files that are staged for this commit.
for file in $(git diff --cached --name-only --diff-filter=d | grep -E '^inventories/[^/]+/group_vars/all/vault\.yaml$'); do
    if git show :"$file" | grep -q '^\$ANSIBLE_VAULT;'; then
        echo "Vault Encrypted. Safe to commit."
    else
        echo "Vault not encrypted! Run 'ansible-vault encrypt \"$file\"' and try again."
        exit 1
    fi
done
EOT

cat <<'EOT' > .git/hooks/pre-push
#!/bin/sh
# Block a push if any commit being pushed contains an unencrypted vault file.
# stdin lines: <local ref> <local sha> <remote ref> <remote sha>
zero=$(git hash-object --stdin </dev/null | tr '0-9a-f' '0')
status=0
while read -r local_ref local_sha remote_ref remote_sha; do
    [ "$local_sha" = "$zero" ] && continue  # deleting a remote branch
    if [ "$remote_sha" = "$zero" ]; then
        range="$local_sha --not --remotes"  # new branch: commits not on any remote
    else
        range="$remote_sha..$local_sha"
    fi
    for commit in $(git rev-list $range); do
        for file in $(git diff-tree -m -r --no-commit-id --name-only --diff-filter=d "$commit" \
                | grep -E '^inventories/[^/]+/group_vars/all/vault\.yaml$' | sort -u); do
            if ! git show "$commit:$file" | grep -q '^\$ANSIBLE_VAULT;'; then
                echo "Push blocked: $file is NOT encrypted in commit $(git rev-parse --short "$commit")." >&2
                status=1
            fi
        done
    done
done
[ $status -ne 0 ] && echo "Fix the commit(s) (rewrite history so no commit holds the plaintext) before pushing." >&2
exit $status
EOT

chmod +x .git/hooks/pre-commit .git/hooks/pre-push
echo "Installed pre-commit and pre-push vault hooks."
