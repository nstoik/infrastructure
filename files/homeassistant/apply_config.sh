#!/bin/sh
# Apply a Home Assistant config bundle on Home Assistant OS. Run over SSH by
# playbooks/homeassistant_config.yaml (the OS has no Python, so this isn't an
# Ansible module). POSIX sh: the OS shell is BusyBox.
#
# Usage: sh -s -- <config dir> <bundle.tar.gz> < apply_config.sh
#
# Swaps in each managed path that differs from the bundle, then runs
# `ha core check`. If the check fails, the previous files are restored and
# the script exits 1, so the running Home Assistant is never left with a
# config it can't load. Prints CHANGED=<paths> and one of:
#   RESULT=unchanged  nothing differed
#   RESULT=reload     only reloadable paths changed
#   RESULT=restart    anything else changed
set -eu

config_dir=$1
bundle=$2

# Paths the config repo owns; everything else in the config dir (.storage,
# the UI's automations.yaml/scripts.yaml/scenes.yaml, the database) is left
# alone.
managed="configuration.yaml secrets.yaml automations scripts packages dashboards themes"
# Changes limited to these need only a reload (YAML dashboards are re-read
# on a browser refresh).
reloadable="automations scripts dashboards"

# Same filesystem as the config dir, so the swaps are plain renames
work=$(mktemp -d "${config_dir%/*}/.ha-config-deploy.XXXXXX")
trap 'rm -rf "$work" "$bundle"' EXIT
mkdir "$work/new" "$work/old"
tar -C "$work/new" -oxzf "$bundle"

# Checksum of a file or a whole directory tree; "absent" if missing
checksum() {
    if [ -e "$1" ]; then
        (cd "$1/.." && find "${1##*/}" -type f -exec sha256sum {} + | sort | sha256sum)
    else
        echo absent
    fi
}

changed=""
for path in $managed; do
    if [ "$(checksum "$config_dir/$path")" != "$(checksum "$work/new/$path")" ]; then
        changed="$changed $path"
    fi
done

if [ -z "$changed" ]; then
    echo "RESULT=unchanged"
    exit 0
fi

restore() {
    for path in $changed; do
        rm -rf "${config_dir:?}/$path"
        if [ -e "$work/old/$path" ]; then
            mv "$work/old/$path" "$config_dir/$path"
        fi
    done
}

for path in $changed; do
    if [ -e "$config_dir/$path" ]; then
        mv "$config_dir/$path" "$work/old/$path"
    fi
    if [ -e "$work/new/$path" ]; then
        mv "$work/new/$path" "$config_dir/$path"
    fi
done

if ! check_output=$(ha core check 2>&1); then
    restore
    echo "$check_output" >&2
    echo "ha core check failed; the previous config was restored" >&2
    exit 1
fi

result=reload
for path in $changed; do
    case " $reloadable " in
        *" $path "*) ;;
        *) result=restart ;;
    esac
done

echo "CHANGED=${changed# }"
echo "RESULT=$result"
