# Bootstrap and Disaster Recovery

How to rebuild the home lab from a laptop or PC when pve3, and every VM on it (including any ops VM), is gone. Work through it top to bottom. The steps link to the existing docs instead of repeating them.

## What must survive outside pve3

The rebuild depends only on the things below. Check them now and then, not just during a disaster.

- [ ] **GitHub**: this repo, [dotfiles](https://github.com/nstoik/dotfiles) (the base role links `authorized_keys` from it) and [homeassistant-config](https://github.com/nstoik/homeassistant-config). Nothing exists only on a home machine: push branches you care about.
- [ ] **Bitwarden**:
  - the vault password for each inventory (`vault_pass.txt`, `vault_pass_<inventory>.txt`)
  - the SSH keys (served by the Bitwarden SSH agent, see [SETUP.md](SETUP.md#bitwarden-ssh-agent))
  - the logins for AWS, DigitalOcean, Cloudflare, Tailscale and GitHub
  - the Home Assistant backup encryption key
- [ ] **The vault** (in this repo, encrypted) holds everything else: the rclone crypt passwords and AWS keys for the Glacier copy, the ZFS encryption passphrases, API tokens. Without the vault password from Bitwarden, the Glacier copy can't be decrypted.
- [ ] **PBS** (`pbs.home.stechsolutions.ca`, a separate machine) holds the VM backups (daily `backup-daily` job on pve3).
- [ ] **AWS S3 Deep Archive** (bucket `rclone-glacier-backup`, `ca-west-1`) holds the photos, business data and safekeep files. PBS uploads them every night with rclone, after syncoid copies them from storage.
- [ ] A **Proxmox VE install USB** (and a PBS one), or a way to make one.

What isn't covered yet: there is no offsite copy of the VM backups. If PBS is lost together with pve3, the VMs are rebuilt from this repo (step 5), and only the Glacier data is restored. An offsite PBS at a second location is planned for later.

## What the ops VM must not be the only copy of

When an ops VM runs scheduled Ansible, these must still live elsewhere:

- The vault password (Bitwarden) and the repo and its branches (GitHub).
- Keys: the laptop path always works with your own key from Bitwarden and dotfiles. A key made for the ops VM is one the repo deploys, so it can be thrown away and made again.
- Tokens it uses (Renovate, Grafana, Healthchecks): in the vault.
- Any reports or logs worth keeping.

## 1. Set up a controller on a laptop or PC

- [ ] Install Linux or WSL with git, then the tools in [SETUP.md](SETUP.md#prerequisites) (pipx, ansible-core and its injected packages, ansible-lint, yamllint).
- [ ] Unlock Bitwarden and turn on its SSH agent; `ssh-add -l` lists the keys.
- [ ] Clone the repos side by side in `~/GitHub`: `infrastructure` and `dotfiles`.
- [ ] In `infrastructure`:
  - [ ] `ansible-galaxy install -r requirements.yaml`
  - [ ] write `vault_pass.txt` from Bitwarden (mode 0600, never committed)
  - [ ] create `.env` ([SETUP.md](SETUP.md#4-environment-variables))
  - [ ] `./scripts/git-init.sh`
  - [ ] `source scripts/setenv.sh && source scripts/select-inventory.sh home`
- [ ] **DNS:** the Pi-holes run on pve3, so `*.home.stechsolutions.ca` names don't resolve until they're back. Until step 4, point the controller at a public resolver and add the hosts you need to `/etc/hosts`:

  ```text
  10.10.5.8   pve3.home.stechsolutions.ca pve3
  10.10.5.9   pbs.home.stechsolutions.ca pbs
  10.10.1.11  pihole-1.home.stechsolutions.ca pihole-1
  10.10.5.11  pihole-2.home.stechsolutions.ca pihole-2
  ```

  Other addresses are in `inventories/home/group_vars/pihole.yaml` (`pihole_dns_entries`). Remove these lines once the Pi-holes answer.
- [ ] Check the vault opens: `ansible-vault view inventories/home/group_vars/all/vault.yaml | head -1`

## 2. Rebuild pve3

- [ ] Install Proxmox VE from the USB on a ZFS mirror, then follow [proxmox.md](services/proxmox.md#proxmox-hosts-manual-configuration) for the network file, root SSH key and API tokens. Update the token secrets in the vault if you make new ones.
- [ ] Do the PCI passthrough steps in the same section (VT-d in the BIOS, IOMMU in GRUB, VFIO modules) before starting docker-01, which uses the NVIDIA GPU.
- [ ] If the `data` pool's disks survived: `zpool import -f data`, then add it back as storage in Proxmox under the same name (`data`).
- [ ] `ansible-playbook playbooks/proxmox/pve_hosts.yaml --limit=pve3.home.stechsolutions.ca`
- [ ] `ansible-playbook playbooks/proxmox/pve_hosts_templates.yaml --limit=pve3.home.stechsolutions.ca`
- [ ] Add the PBS storage by hand in **Datacenter → Storage → Add → Proxmox Backup Server**: ID `pbs`, server `pbs.home.stechsolutions.ca`, datastore `pbs`, and the PBS user's password and fingerprint. The repo doesn't manage it. Recreate the `backup-daily` job by hand too, under **Datacenter → Backup**: all VMs, daily at 04:30, to `pbs`, with the hook script `/usr/local/bin/vzdump-hook-script.py` that `pve_hosts.yaml` installs. The repo doesn't manage the job.

## 3. If PBS is also lost

- [ ] Reinstall PBS and follow [proxmox.md](services/proxmox.md#proxmox-hosts-manual-configuration) for its setup and tokens.
- [ ] `ansible-playbook playbooks/proxmox/pbs_hosts.yaml`. This recreates the ZFS pools, the `backup/backup` dataset with its encryption key from the vault, syncoid and the rclone jobs.
- [ ] Skip the PBS restores in step 4. Rebuild every VM from the repo (step 5), then restore the data from Glacier (step 6).

## 4. Restore the VMs from PBS, in order

Restore each VM from **pbs** in the Proxmox web page (select the backup, **Restore**, keep the same VM ID), start it, and check it before moving on. The order puts what the others need first.

- [ ] **pihole-1 (100) and pihole-2 (101)**: DNS. Then remove the `/etc/hosts` lines from step 1.
- [ ] **storage (353)**: NFS for the docker hosts. Its data pools are on passthrough disks, so they survive a pve3 reinstall. After a restore, check `zpool status` on storage and that the NFS exports answer.
- [ ] **docker-02 (354)**: Traefik and monitoring (Prometheus, Grafana, Loki), plus the tools stacks.
- [ ] **docker-01 (352)**: media and downloads. Check it mounts storage's NFS shares.
- [ ] **vpn (355)**
- [ ] **homeassistant (356)**. If its backup is missing, see step 5.
- [ ] Later VMs when they exist (git server, ops VM). The ops VM goes last: nothing depends on it.
- [ ] Run `ansible-playbook playbooks/proxmox/proxmox_vms_add.yaml --limit=pihole:proxmox_nodes` to confirm the VM settings match the repo (it doesn't touch VMs that exist), then `ansible-playbook playbooks/hosts_configure.yaml --check` for drift.

## 5. Rebuild a VM from the repo (no backup)

- [ ] Create it: `ansible-playbook playbooks/proxmox/proxmox_vms_add.yaml --limit=pihole:proxmox_nodes:<vm name>` ([proxmox.md](services/proxmox.md#adding-vms)).
- [ ] Configure it: `ansible-playbook playbooks/hosts_configure.yaml --limit=<vm name>`
- [ ] Docker hosts: `ansible-playbook playbooks/docker_compose.yaml --limit=<vm name>`, then the manual steps for each service in [MANUAL_CONFIG.md](MANUAL_CONFIG.md) and [media.md](services/media.md). App data that lived only on the VM's disks is lost; data on storage's NFS shares isn't.
- [ ] storage: after `hosts_configure`, import its pools with `zpool import`; the data is on the passthrough disks.
- [ ] Home Assistant: `proxmox_vms_add.yaml` creates the appliance VM, then follow [homeassistant.md](services/homeassistant.md). Restore its last backup with the encryption key from Bitwarden, or set it up fresh from the config repo.

## 6. Restore photos and business data from Glacier

The nightly rclone jobs on PBS copy `pictures`, `stechsolutions` and `safekeep` from `/mnt/zfs/backup` to S3 Deep Archive, encrypted with rclone crypt.

- [ ] Make sure PBS (or any host where the rclone role has run) has the rclone config. `pbs_hosts.yaml` writes it from the vault.
- [ ] Follow [Restoring from AWS S3 Deep-Archive](MANUAL_CONFIG.md#restoring-from-aws-s3-deep-archive): find the encrypted path, start the thaw (Bulk takes up to 48 hours), wait, then `rclone copy` back to the dataset.
- [ ] Copy the restored data back to storage, where the originals live. Syncoid then takes over again.

## 7. Practise once a year

- [ ] From the laptop (not the main PC), set up the controller from step 1 and run `ansible-playbook playbooks/proxmox/pve_hosts.yaml --limit=pve3.home.stechsolutions.ca --check`.
- [ ] Restore one VM from PBS to a spare VM ID, with its network unplugged (**Hardware → Network Device → Disconnect**), start it, check it boots, then delete it.
- [ ] Restore one small folder from Glacier with step 6.
- [ ] Walk through "What must survive outside pve3" and fix anything that has drifted.
- [ ] Fix this runbook where it was wrong.
