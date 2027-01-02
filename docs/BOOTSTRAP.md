# Bootstrap and Disaster Recovery

How to rebuild the home lab from a laptop or PC when pve3, and every VM on it (including the ops VM), is gone. Work through it top to bottom.

## What must survive outside pve3

The rebuild depends only on the things below. Check them now and then, not just during a disaster.

- [ ] **GitHub**: this repo, [dotfiles](https://github.com/nstoik/dotfiles) (the base role links `authorized_keys` from it) and [homeassistant-config](https://github.com/nstoik/homeassistant-config). Nothing exists only on a home machine: push branches you care about.
- [ ] **Bitwarden**:
  - the vault password for each inventory (`vault_pass.txt`, `vault_pass_<inventory>.txt`)
  - the SSH keys (served by the Bitwarden SSH agent, see [SETUP.md](SETUP.md#bitwarden-ssh-agent))
  - the logins for AWS, DigitalOcean, Cloudflare, Tailscale and GitHub
  - the Home Assistant backup encryption key
- [ ] **Bitwarden backups** in the safety deposit box: an offline copy for when Bitwarden itself can't be reached. Refresh them when the vault passwords or SSH keys change.
- [ ] **The vault** (in this repo, encrypted) holds everything else: the rclone crypt passwords and AWS keys for the Glacier copy, the ZFS encryption passphrases, API tokens. Without the vault password from Bitwarden, the Glacier copy can't be decrypted.
- [ ] **PBS** (`pbs.home.stechsolutions.ca`, a separate machine) holds the VM backups (daily `backup-daily` job on pve3).
- [ ] **AWS S3 Deep Archive** (bucket `rclone-glacier-backup`, `ca-west-1`) holds the photos, business data and safekeep files. PBS uploads them every night with rclone, after syncoid copies them from storage.
- [ ] A **Proxmox VE install USB** (and a PBS one), or a way to make one.
- [ ] **The ops VM** (`ops`, 357) holds nothing that isn't also in GitHub, Bitwarden or the vault, so it can be rebuilt from the repo instead of restored. The laptop path uses your key from Bitwarden and connects as `nelson`, never as the `ansible` user, whose key only works from ops.

Not covered yet: there is no offsite copy of the VM backups. An offsite PBS at a second location is planned for later.

## 1. Set up a controller on a laptop or PC

- [ ] Set up the machine as a workstation: WSL and dotfiles from the [workstations inventory](inventories/workstations/README.md#wsl-setup) (your laptop is `DESKTOP-3PU4LF6` there), cloning `infrastructure` and `dotfiles` side by side in `~/GitHub`.
- [ ] Follow [SETUP.md](SETUP.md) from the top, with `vault_pass.txt` from Bitwarden. Then `source scripts/setenv.sh && source scripts/select-inventory.sh home`.
- [ ] **DNS:** the Pi-holes run on pve3, so `*.home.stechsolutions.ca` names don't resolve until they're back. Until step 4, point the controller at a public resolver and add the hosts you need to `/etc/hosts`:

  ```text
  10.10.5.8   pve3.home.stechsolutions.ca pve3
  10.10.5.9   pbs.home.stechsolutions.ca pbs
  10.10.1.11  pihole-1.home.stechsolutions.ca pihole-1
  10.10.5.11  pihole-2.home.stechsolutions.ca pihole-2
  ```

  Other addresses are in `inventories/home/group_vars/pihole.yaml` (`pihole_dns_entries`).
- [ ] Check the vault opens: `ansible-vault view inventories/home/group_vars/all/vault.yaml | head -1`

## 2. If PBS is also lost

PBS doesn't depend on pve3, so do this while pve3 installs. Finish it before the `pve_hosts.yaml` run in step 3, which adds PBS as storage on pve3.

- [ ] Reinstall PBS and follow [proxmox.md](services/proxmox.md#proxmox-hosts-manual-configuration) for its setup and tokens.
- [ ] `ansible-playbook playbooks/proxmox/pbs_hosts.yaml`. This recreates the ZFS pools, the `backup/backup` dataset with its encryption key from the vault, the ACME certificate, syncoid and the rclone jobs.
- [ ] Start the Glacier thaw now (step 6). It takes up to 48 hours, so it runs while the VMs are rebuilt.
- [ ] Skip the PBS restores in step 4: every VM is rebuilt from the repo in step 5.

## 3. Rebuild pve3

- [ ] Install Proxmox VE from the USB, then follow [proxmox.md](services/proxmox.md#proxmox-hosts-manual-configuration) for the network file, root SSH key and API tokens. Update the token secrets in the vault if you make new ones.
- [ ] Do the PCI passthrough steps in the same section before starting docker-01, which uses the NVIDIA GPU.
- [ ] If the `data` pool's disks survived: `zpool import -f data`, then add it back as storage in Proxmox under the same name (`data`).
- [ ] pve3 also resolves names through the Pi-holes, so add `10.10.5.9 pbs.home.stechsolutions.ca pbs` to pve3's own `/etc/hosts` until they're back.
- [ ] `ansible-playbook playbooks/proxmox/pve_hosts.yaml --limit=pve3.home.stechsolutions.ca`. Besides the host setup, this adds the `pbs` storage and the `backup-daily` job (all VMs, 04:30, with the backup hook script).
- [ ] Check both are there: `pvesm status` lists `pbs` as active, and **Datacenter → Backup** lists `backup-daily`.

## 4. Restore the VMs from PBS

No backup for a VM, or PBS was lost? Use step 5 for it instead.

Restore each VM from **pbs** in the Proxmox web page (select the backup, **Restore**, keep the same VM ID). The first two are needed by the rest, so restore and check them first; the others can restore together.

- [ ] **pihole-1 (100) and pihole-2 (101)**: DNS. Then remove the `/etc/hosts` lines from step 1 and from pve3.
- [ ] **storage (353)**: NFS for the docker hosts. Its data pools are on passthrough disks, so they survive a pve3 reinstall. Check `zpool status` on storage and that the NFS exports answer.
- [ ] Then together:
  - [ ] **docker-02 (354)**: Traefik and monitoring (Prometheus, Grafana, Loki), plus the tools stacks.
  - [ ] **docker-01 (352)**: media and downloads. Check it mounts storage's NFS shares.
  - [ ] **vpn (355)**
  - [ ] **homeassistant (356)**
  - [ ] **ops (357)**: nothing depends on it.
  - [ ] Later VMs when they exist (git server).
- [ ] `ansible-playbook playbooks/hosts_configure.yaml --check` for drift.

## 5. Rebuild VMs from the repo (no backup)

Rebuild every VM that needs it in one pass: put them all in each `--limit`, not one run per VM.

- [ ] Templates: `ansible-playbook playbooks/proxmox/pve_hosts_templates.yaml --limit=pve3.home.stechsolutions.ca`
- [ ] Create them: `ansible-playbook playbooks/proxmox/proxmox_vms_add.yaml --limit=pihole:proxmox_nodes:<vm1>:<vm2>` ([proxmox.md](services/proxmox.md#adding-vms)).
- [ ] Configure them: `ansible-playbook playbooks/hosts_configure.yaml --limit=<vm1>,<vm2>`
- [ ] Docker hosts: `ansible-playbook playbooks/docker_compose.yaml --limit=<docker hosts>`, then the manual steps for each service in [MANUAL_CONFIG.md](MANUAL_CONFIG.md) and [media.md](services/media.md). App data that lived only on the VM's disks is lost; data on storage's NFS shares isn't.
- [ ] storage: after `hosts_configure`, import its pools with `zpool import`; the data is on the passthrough disks.
- [ ] Home Assistant: `proxmox_vms_add.yaml` creates the appliance VM, then follow [homeassistant.md](services/homeassistant.md). Restore its last backup with the encryption key from Bitwarden, or set it up fresh from the config repo.

## 6. Restore photos and business data from Glacier

The nightly rclone jobs on PBS copy `pictures`, `stechsolutions` and `safekeep` from `/mnt/zfs/backup` to S3 Deep Archive, encrypted with rclone crypt. If PBS was lost, the thaw was already started in step 2.

- [ ] Make sure PBS has the rclone config. `pbs_hosts.yaml` writes it from the vault.
- [ ] Follow [Restoring from AWS S3 Deep-Archive](MANUAL_CONFIG.md#restoring-from-aws-s3-deep-archive), back to the dataset.
- [ ] Copy the restored data back to storage, where the originals live. Syncoid then takes over again.

## 7. Practise once a year

A short drill that proves the pieces still work. It fits in an afternoon if the Glacier thaw is started the day before.

**The day before**
- [ ] Pick one small folder (a few photos) from `pictures` and start its thaw (step 6) with `-o restore-priority=Standard`: about 12 hours, and pennies for a few photos.

**Laptop dry run**
- [ ] On the laptop (not the main PC), bring the controller up to date with step 1: pull both repos, then `ansible-galaxy install -r requirements.yaml`.
- [ ] `ansible-vault view inventories/home/group_vars/all/vault.yaml | head -1` shows the vault, which proves the vault password works.
- [ ] `ansible 'pve3*:pbs*' -m ping` answers `pong` from both, which proves the SSH keys work.
- [ ] `ansible-playbook playbooks/proxmox/pve_hosts.yaml --limit=pve3.home.stechsolutions.ca --check` ends with `failed=0 unreachable=0`. A few `changed` lines are fine (drift to look at later); errors aren't.

**VM restore from PBS**
- [ ] Pick docker-02 (354): it has no passthrough devices. Don't use storage or docker-01, because their passthrough disks and GPU would be taken from the running VMs.
- [ ] In the Proxmox web page, restore its latest backup from **pbs** to a spare ID (e.g. 9354), with **Start after restore** off.
- [ ] Before starting it, cut its network so it can't clash with the real docker-02: **Hardware → Network Device → Edit → Disconnect**.
- [ ] Start it and log in on the **Console** tab:
  - [ ] it boots to a login prompt, and `systemctl --failed` lists nothing important
  - [ ] `df -h` shows the `docker_mounts` disks mounted, with data in them (`ls ~/docker_mounts/monitoring`)
  - [ ] `docker ps` shows the containers starting (some will complain about the network; that's expected)
- [ ] Clean up: stop it and destroy it (**More → Remove**, with **Purge from job configurations** ticked), so it isn't backed up by `backup-daily` that night.

**Glacier restore**
- [ ] Copy the thawed folder into `/tmp/glacier_restore` on PBS (step 6).
- [ ] Check it against the copy PBS still has: `diff -r /tmp/glacier_restore "/mnt/zfs/backup/pictures/<folder>"` prints nothing when every file matches. Open one or two photos as a spot check.
- [ ] Clean up: `rm -rf /tmp/glacier_restore`. The thawed copy in S3 expires by itself after `restore-days`.

**Wrap up**
- [ ] Walk through "What must survive outside pve3" and fix anything that has drifted.
- [ ] Fix this runbook where it was wrong.
- [ ] Add a line to the log below and commit it.

### Practice log

| Date | Laptop dry run | VM restore | Glacier restore | Notes |
|---|---|---|---|---|
| | | | | |
