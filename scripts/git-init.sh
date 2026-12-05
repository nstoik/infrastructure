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

# git pathspec matching every inventory's vault file (written into both hooks)
VAULT_PATHSPEC=':(glob)inventories/*/group_vars/all/vault.yaml'

cat <<'EOT' | sed "s|@VAULT_PATHSPEC@|$VAULT_PATHSPEC|" > .git/hooks/pre-commit
#!/bin/sh
# Ensure any vault files are encrypted before allowing a commit.
# Only checks vault files that are staged for this commit.
for file in $(git diff --cached --name-only --diff-filter=d -- '@VAULT_PATHSPEC@'); do
    if git show :"$file" | grep -q '^\$ANSIBLE_VAULT;'; then
        echo "Vault Encrypted. Safe to commit."
    else
        echo "Vault not encrypted! Run 'ansible-vault encrypt \"$file\"' and try again."
        exit 1
    fi
done
EOT

cat <<'EOT' | sed "s|@VAULT_PATHSPEC@|$VAULT_PATHSPEC|" > .git/hooks/pre-push
#!/bin/sh
# Block a push if any commit being pushed contains an unencrypted vault file.
# stdin lines: <local ref> <local sha> <remote ref> <remote sha>
is_zero() { case $1 in *[!0]*) return 1 ;; esac; }
status=0
while read -r local_ref local_sha remote_ref remote_sha; do
    is_zero "$local_sha" && continue  # deleting a remote branch
    if is_zero "$remote_sha"; then
        range="$local_sha --not --remotes"  # new branch: commits not on any remote
    else
        range="$remote_sha..$local_sha"
    fi
    # One git call lists every (commit, vault file) pair in the range
    for pair in $(git log -m --diff-filter=d --name-only --format='%H:' $range -- '@VAULT_PATHSPEC@' \
            | awk '/:$/ { c = $0; next } NF { print c $0 }' | sort -u); do
        if ! git show "$pair" | grep -q '^\$ANSIBLE_VAULT;'; then
            echo "Push blocked: ${pair#*:} is NOT encrypted in commit $(echo "$pair" | cut -c1-7)." >&2
            status=1
        fi
    done
done
[ $status -ne 0 ] && echo "Fix the commit(s) (rewrite history so no commit holds the plaintext) before pushing." >&2
exit $status
EOT

chmod +x .git/hooks/pre-commit .git/hooks/pre-push
echo "Installed pre-commit and pre-push vault hooks."
