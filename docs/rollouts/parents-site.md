# Parents-site rollout — client_parents

> Living document tracking the rollout of `client_parents`.
> Remove sections as they ship and graduate to the regular per-inventory docs.

## Status summary

- **Plan A — Barn renter VLAN**: ✅ Complete. Fiber run, switches installed, VLAN 30 + firewall rules configured.
- **Plan B — `client_parents` inventory + new Proxmox nodes**: 🟡 Repo work done (inventory, vault,
  `select-inventory.sh`, `vpn.parents` in `home`). Remaining: bootstrap pve1 and pve2 with Ansible (see Plan B → Remaining steps).
- **Plan C — Frigate, PBS**: 🔲 Pending Plan B; done in a separate PR. C.1 VM migration physically done.
  PBS box (old node) racked and online; datastore config pending (C.3).

## Shared facts

- Server/device LAN: `10.200.1.0/24` (Proxmox nodes, cameras, network gear).
- WiFi/user LAN: `10.200.2.0/24` (separate, not managed here).
- Hosts (all reachable on SSH, verified 2026-12-06):
  - `pve1.internal.arniekaren.ca` → `10.200.1.4` (house). System hostname is `pve`; inventory uses `pve1`
    with `ansible_host` — no rename needed. Proxmox VE 9.1, runs the `ha` and `vpn.parents` VMs.
    Not yet bootstrapped (only `root` exists).
  - `pve2.internal.arniekaren.ca` → `10.200.1.5` (shop; BIOS VT-d enabled). Not yet bootstrapped. Its root
    password differs from pve1's — stored as `secret_pve2_root_password`.
  - `pbs.internal.arniekaren.ca` → `10.200.1.3` (old node, reinstalled as PBS — Plan C.3).
  - `vpn.parents` (VM on pve1, formerly `vpn.arnie-karen`) → `10.200.1.8` on the site LAN; Tailscale
    `100.103.27.144` (machine still named `vpn-arnie-karen.tailfacdb.ts.net`). Managed from the **`home`**
    inventory (`inventories/home/host_vars/vpn.parents.yaml`), since it is Nelson's infrastructure.
  - `ha` → Home Assistant OS VM on pve1. Declared in the inventory for tracking only (no SSH).
- **How Ansible reaches `10.200.1.x`:**
  - **Now:** a VPN client on Nelson's PC routes the site LAN directly. No jump host or extra SSH args.
  - **Long term:** Tailscale, with `vpn.parents` advertising `10.200.1.0/24` as a subnet route.
- Domain `arniekaren.ca` not yet registered — internal names only for now.
- Modeled on `inventories/client_welca` (no ACME, `local-zfs` storage, daily backups, ntfy notifications).
- UPS is an EcoFlow → `proxmox_nut_configure: false` across the inventory.
- Frigate hwaccel: Intel iGPU on pve2 → `preset-vaapi` + `/dev/dri` passthrough.

## Remaining pre-work checklist

### Plan B (this PR)
- Add `secret_pve2_root_password` to the `client_parents` vault.
- Bootstrap pve1, then pve2 (see Plan B → Remaining steps).

### Plan C (separate PR)
- Frigate host_vars with the 3 existing cameras, using the shared `files/frigate/config.yaml.j2`
  template from #178. That template uses one `secret_camera_password`; the per-camera secrets planned
  here (`secret_camera_<name>_rtsp`) need a small template change.
- Pre-fill `host_vars/pbs.internal.arniekaren.ca.yaml` (`ansible_host: 10.200.1.3`) and the
  commented-out `proxmox_storage` blocks for pve1/pve2.

### On-site / remote manual work
- pve2 iGPU passthrough (remote, once bootstrapped): `intel_iommu=on iommu=pt` in GRUB, blacklist `i915`,
  bind iGPU to `vfio-pci`. Verify with `lspci -nnk | grep vfio-pci`.
- If recordings strategy is Option A: physically install recording drives in pve2.
- Install the 4 new cameras (when they arrive / on a later visit).
- Configure PBS datastore (layout still open — see Plan C open items).

---

# Plan B — Bootstrap `client_parents` inventory + new Proxmox nodes

## What's in the repo

- `inventories/client_parents/`, modeled on `client_welca`:
  - `inventory.yaml`: `proxmox_nodes` = pve1, pve2; `proxmox_pbs` empty until Plan C.3;
    `ha` as a bare host for tracking only.
  - `group_vars/all/main.yaml`: `default_user: arnie` plus `nelson` (dotfiles, SSH keys), America/Edmonton.
  - `group_vars/all/vault.yaml` (encrypted, vault ID `client_parents`) and `vault.yaml.example`.
  - `group_vars/proxmox_nodes.yaml`: `local-zfs`, no ACME/healthchecks/scrutiny, Ubuntu 24.04 template
    (id 9001), ntfy → `https://ntfy.stechsolutions.ca/Proxmox`, daily 04:30 backup to `local`
    (`backup-daily`; replaced by a PBS job in C.3), `arnie@pam` in Admins.
  - `host_vars/pve1…` and `host_vars/pve2…`: `ansible_host`, `proxmox_nut_configure: false`,
    `proxmox_storage` commented out until PBS exists. pve2 sets `proxmox_root_password`.
  - `proxmox_vms/hosts.yaml`: empty skeleton (Frigate added in C.2). `ha` stays out of it because
    `start_vm.yaml` runs `cloud-init status --wait` over SSH, which fails on HAOS.
- `scripts/select-inventory.sh`: `client_parents` case.
- `home` inventory: `vpn.arnie-karen` renamed to `vpn.parents`. It stays in `home` (not moved to
  `client_parents`, as originally planned) and still connects as `arnie` until migrated to `nelson`
  (TODOs in its host_vars).
- `pve_hosts.yaml` / `pbs_hosts.yaml`: the root bootstrap play uses
  `proxmox_root_password | default(secret_user_password)`, so a node can have its own root password.

## Remaining steps

Run from the repo root. `select-inventory.sh` must be **sourced**, not executed:

```bash
source scripts/setenv.sh
source scripts/select-inventory.sh client_parents
ansible-vault edit inventories/client_parents/group_vars/all/vault.yaml   # add secret_pve2_root_password

# Bootstrap (logs in as root with the vault password and creates arnie/nelson)
ansible-playbook playbooks/proxmox/pve_hosts.yaml --limit pve1.internal.arniekaren.ca
ansible-playbook playbooks/proxmox/pve_hosts.yaml --limit pve2.internal.arniekaren.ca
ansible-playbook playbooks/proxmox/pve_hosts_templates.yaml
ansible-playbook playbooks/hosts_configure.yaml --limit proxmox_nodes --check
```

Notes:
- A `--check` run of `pve_hosts.yaml` can't get past user creation on a node that hasn't been bootstrapped
  (the dotfiles step runs as `nelson`, who doesn't exist yet). The first real run is the real test.
- pve1 had 251 upgradable packages (2026-12-06) and runs live VMs. The base role dist-upgrades but does not
  reboot Proxmox nodes. To defer the upgrade on the first run, add `-e base_apt_update_packages=false`.
- Always pass `--limit`: `ha` has no SSH, so plays targeting `all` report it unreachable.

## Verification

- pve1 and pve2 configured and idempotent on re-run.
- `arnie` and `nelson` can SSH to both nodes with their keys.
- pve2's iGPU shows the `vfio-pci` driver (after the manual passthrough steps).
- `home` inventory parses cleanly; `vpn.parents` reachable.

## Open items

- `vpn.parents` host_vars has `ansible_host: 10.50.50.3`, which doesn't respond (2026-12-06). Its LAN
  address is `10.200.1.8`; switch to the Tailscale address once the subnet route is set up.
- Migrate `vpn.parents` from the `arnie` user to `nelson`, then remove `secret_become_pass_arnie` from the
  `home` vault (steps in its host_vars).
- Rename the Tailscale machine `vpn-arnie-karen` to `vpn-parents`.
- Root cause of the earlier `vpn.arnie-karen` outage unknown — suspect a bad cable/plug at the house.

---

# Plan C — Deploy Frigate, repurpose old node as PBS

## Context

With Plan B complete, this plan provisions Frigate on pve2, onboards cameras, and
repurposes the old node as PBS. VM migration (C.1) is physically done — HA and
`vpn.parents` are on pve1.

## Sub-plan C.1 — Inventory verification (physical migration done)

VMs are already on pve1. Once Tailscale is restored:
- `ansible -m ping vpn.parents` from the `home` inventory.
- HA web UI reachable; integrations and devices online.
- Re-run `proxmox_vms_add.yaml --check` to confirm no-ops on `vpn.parents`.

**`ha` host_vars:** Assume HAOS (no `ha*.yaml` in home's inventory confirms this).
Do not put `ha` in `proxmox_vms/hosts.yaml` or the `proxmox_vms` group. Declare
only as a top-level `all.hosts` entry for tracking. If it turns out to be HA
Container on Linux, add full host_vars and include in `proxmox_vms` group.

## Sub-plan C.2 — Provision Frigate on pve2 + onboard 3 existing cameras

### Files to create

#### `host_vars/<frigate>.yaml`
```yaml
base_docker_install: true
base_docker_config: true

frigate_cameras_existing:
  - name: front_door            # placeholder names
    rtsp_url: "{{ secret_camera_front_door_rtsp }}"
  - name: backyard
    rtsp_url: "{{ secret_camera_backyard_rtsp }}"
  - name: driveway
    rtsp_url: "{{ secret_camera_driveway_rtsp }}"

frigate_cameras_pending: []   # populated as new cameras land

frigate_record_retention_days: 14   # confirm at execution
frigate_detect_objects: ["person", "car", "dog", "cat"]
frigate_hwaccel: "preset-vaapi"     # Intel iGPU via VAAPI
```

#### `proxmox_vms/hosts.yaml` — Frigate entry
```yaml
- name: frigate
  node: pve2
  vmid: 200
  network:
    ip: "10.200.1.20"
    gateway: "10.200.1.1"
  proxmox_vm:
    template_id: 9001
    name: frigate
    name_fqdn: frigate
    cores: 8
    memory: 12288
    balloon: 8192
    disk_size: "64G"
    net0: "virtio,bridge=vmbr0"
    ipconfig0: "ip={{ network.ip }}/24,gw={{ network.gateway }}"
    start_onboot: true
  pci_devices:
    - host: "<pve2 iGPU PCI address from lspci -nn>"
      pcie: 1
  passthrough_disks: [...]   # see recordings storage below
```

#### Recordings storage — hardware decision required

`roles/proxmox/tasks/attach_disks.yaml:30-42` only supports `passthrough_disks`
(raw devices) and `virtual_disks` (existing devices) — it cannot create new virtual
disks. Two options:

**Option A (recommended):** pve2 ships with dedicated recording drives. Passthrough
into the Frigate VM via `passthrough_disks`; create ZFS pool inside the VM and mount
at `/media/frigate`. See `inventories/client_welca/host_vars/video.internal.welca.ca.yaml`.

**Option B (simpler):** Manually pre-create a virtual disk before `proxmox_vms_add.yaml`:
`qm set 200 --scsi1 local-zfs:1024`. Then reference in `virtual_disks`.

#### Vault additions
- `secret_camera_front_door_rtsp`, `secret_camera_backyard_rtsp`, `secret_camera_driveway_rtsp`

### Frigate compose + config

- Compose template: `inventories/client_parents/host_vars/<frigate>/docker_compose/frigate.yaml.j2`
- App config template: `files/frigate/config.yml.j2`
- No Traefik — UI reachable directly on `10.200.1.20:5000` or via Tailscale.
- Use the `new-docker-service` skill to scaffold both files.

Frigate config sketch:
```yaml
mqtt:
  enabled: false   # flip on once HA's broker is reachable
ffmpeg:
  hwaccel_args: "{{ frigate_hwaccel }}"
record:
  enabled: true
  retain:
    days: {{ frigate_record_retention_days }}
    mode: motion
detect:
  enabled: true
objects:
  track: {{ frigate_detect_objects }}
cameras:
{% for cam in (frigate_cameras_existing + frigate_cameras_pending) %}
  {{ cam.name }}:
    ffmpeg:
      inputs:
        - path: "{{ cam.rtsp_url }}"
          roles: [detect, record]
    detect:
      width: 1280
      height: 720
{% endfor %}
```

The compose service uses `/dev/dri:/dev/dri`, `group_add: [<render gid>]`,
`shm_size: 256mb`. After VM boots, run `getent group render | cut -d: -f3` and pin
the render GID into `host_vars/<frigate>.yaml` as `frigate_render_gid`.

### Execution

```bash
source scripts/select-inventory.sh client_parents
ansible-playbook playbooks/proxmox/proxmox_vms_add.yaml
ansible-playbook playbooks/proxmox/proxmox_vms_add_disks_and_pci.yaml
ansible-playbook playbooks/hosts_configure.yaml --limit=frigate
ansible-playbook playbooks/docker_compose.yaml --limit=frigate
```

Run `proxmox_vms_add.yaml --check` first to confirm no-ops on `vpn.parents`.

### Verification

- Frigate web UI reachable on `10.200.1.20`, all 3 cameras live.
- Object detection events appearing for `person` / `car`.
- `intel_gpu_top` inside the VM shows render usage.
- `/media/frigate` filling at the expected rate.

### Sub-plan C.2b — Onboard 4 new cameras (incremental)

Each new camera as it's installed:
1. Add `secret_camera_<name>_rtsp` to the vault.
2. Append to `frigate_cameras_pending` in `host_vars/<frigate>.yaml`.
3. Re-run `playbooks/docker_compose.yaml --limit=frigate`.

## Sub-plan C.3 — Old node → PBS

### Manual steps

Old node already powered off/decommissioned, wiped, and reinstalled as PBS (single
disk, no mirror) with networking on `10.200.1.3` and root SSH — racked and online,
see Shared facts. Left to do:
1. Configure datastore (layout still open — see Open Items).

### Files to add / modify

- `host_vars/<pbs>.yaml` — `ansible_host`, datastore config (modeled on home's PBS).
- `inventory.yaml` — add PBS host to `proxmox_pbs` group.
- `host_vars/pve1.internal.arniekaren.ca.yaml` and `pve2` — add `proxmox_storage`
  block pointing at PBS, single shared namespace `proxmox-vms`
  (mirrors `inventories/home/host_vars/pve3.home.stechsolutions.ca.yaml:9-18`).
- `group_vars/proxmox_nodes.yaml` — switch backups to PBS. **Cannot simply flip
  storage** (`pve_create_backup.yaml:39` short-circuits if id already exists).
  Recommended: use a new id `backup-daily-pbs` with `storage: pbs`, then manually
  delete the old entry: `pvesh delete cluster/backup/backup-daily`.

### Execution

```bash
ansible-playbook playbooks/proxmox/pbs_hosts.yaml
ansible-playbook playbooks/proxmox/pve_hosts.yaml
ssh root@pve1 pvesh delete cluster/backup/backup-daily   # one-time cleanup
```

### Verification

- Trigger a manual backup; confirm it lands in the PBS datastore.
- Confirm scheduled daily backup at 04:30 lands the next morning.

## Open items (Plan C)

- Confirm HA is HAOS vs HA Container on Linux (determines host_vars approach).
- Real camera names + RTSP credentials for the 3 existing cameras.
- Recordings retention target (placeholder 14 days) and disk sizing.
- **Recordings storage strategy** — Option A requires extra physical drives in pve2; decide before ordering hardware.
- Final IP for Frigate VM (placeholder `10.200.1.20`).
- PBS datastore layout (single disk vs ZFS pool).
