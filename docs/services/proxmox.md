# Proxmox Role
The Proxmox role is responsible for managing the Proxmox Virtual Environment (PVE) and Proxmox Backup Server (PBS) hosts. It includes playbooks to configure the hosts, manage VMs and containers, and setup monitoring with Scrutiny. Files are located in the `playbooks/proxmox/` directory.

## Proxmox Hosts Manual Configuration

The following steps are required to setup a new proxmox host manually.

- Install proxmox on the host.
    - Download the ISO and run through the installation process.
    - For Proxmox, install the OS as a ZFS mirror (two disks required). For PBS, the OS can be installed on a single disk.
    - Set the hostname
    - Set the IP address
    - Set the DNS servers
    - Set the gateway
    - Set the root password
    - Set the timezone
- Login and configure the following so that the host can be managed by ansible.
    - Make sure it is accessible via SSH as root (other user is added by ansible)
    - Configure the network interfaces as required.
        - [Example for Proxmox](../../playbooks/proxmox/files/proxmox_interfaces.example) network configuration
        - [Example for PBS](../../playbooks/proxmox/files/pbs_interfaces.example) network configuration
    - Configure the required storage (ZFS pools)
- If PCI passthrough (NIC or GPU) is required, complete the following steps before running VMs with passthrough devices.
    - **Enable VT-d (Intel) or AMD-Vi in the server BIOS/UEFI.** This must be done manually — look under Advanced → CPU Configuration. Without this, IOMMU groups will not be created and passthrough will fail even if kernel flags are set. Verify with: `find /sys/kernel/iommu_groups/ -name '*<pci-id>*'`
    - **Enable IOMMU in GRUB:** edit `/etc/default/grub` and add `intel_iommu=on iommu=pt` (Intel) or `amd_iommu=on iommu=pt` (AMD) to `GRUB_CMDLINE_LINUX_DEFAULT`. Run `update-grub` then reboot.
    - **Load VFIO modules:** create `/etc/modules-load.d/vfio.conf` with the following contents, then run `modprobe vfio vfio_iommu_type1 vfio_pci` to load them immediately without rebooting.
        ```
        vfio
        vfio_iommu_type1
        vfio_pci
        ```
    - Verify IOMMU is active after reboot: `dmesg | grep -e DMAR -e IOMMU | head -5`
- After the ansible configuration is run, the following steps are required to complete the setup.
    - Several services require PBS API tokens. For each token below:
        1. In **Configuration → Access Control → API Tokens**, create the token for the user.
        2. In **Configuration → Access Control → Permissions**, add an `Audit` ACL on `/` for **both** the user (e.g. `homepage@pbs`) and the token (e.g. `homepage@pbs!homepage`). PBS tokens do not inherit user permissions automatically — the token auth ID must have its own ACL entry.
        3. Enter the token secret into `inventories/home/group_vars/all/vault.yaml` under the appropriate key.
        4. Rerun the ansible playbook to apply the token to the relevant service.

        | Service | User | Token name | Token auth ID | Vault key |
        |---|---|---|---|---|
        | Homepage | `homepage@pbs` | `homepage` | `homepage@pbs!homepage` | `secret_pbs_homepage_token` |
        | Prometheus | `prometheus@pbs` | `prometheus` | `prometheus@pbs!prometheus` | `secret_pbs_prometheus_token` |

        Note: for **Proxmox PVE** (not PBS), the Homepage token (`homepage@pve!homepage`) uses the `PVEAuditor` role instead of `Audit`, and tokens do inherit user permissions on PVE — only a single ACL entry for the user is needed.
    - Add the PBS public key for the default user to the `authorized_keys` file in the `dotfiles` repository. This is then synced to the other hosts via the `base` role so the PBS host can pull backups as required.

## Proxmox Hosts Ansible Configuration

Run the following command to configure the PBS hosts. By default, this will run against all the hosts in the `proxmox_pbs` group.

```bash
    ansible-playbook playbooks/proxmox/pbs_hosts.yaml
```


Run the following command to configure the proxmox hosts. By default this will run against all the hosts in the `proxmox_nodes` group.

```bash
    ansible-playbook playbooks/proxmox/pve_hosts.yaml
```

### Scrutiny collector

The repository includes a small Scrutiny collector role that can be installed on Proxmox and PBS hosts to gather SMART and disk health metrics. Enable it by setting `scrutiny_collector_install: true` in the appropriate group vars:

- `inventories/home/group_vars/proxmox_nodes.yaml` (for proxmox hosts)
- `inventories/home/group_vars/proxmox_pbs.yaml` (for PBS hosts)

When enabled, the `playbooks/proxmox/pve_hosts.yaml` and `playbooks/proxmox/pbs_hosts.yaml` playbooks will include the `scrutiny` role and install the collector. See `roles/scrutiny/` for implementation details and `files/scrutiny/scrutiny.yaml.j2` for the container configuration template.

### Proxmox Hosts Templates Configuration

Template cloud images and template container images are downloaded. Each cloud image in `proxmox_cloud_imgs` has a `state`:

- `present`: download the image and build the template if it doesn't exist; an existing template is left as it is.
- `latest`: like `present`, but each run checks the image against the release's `SHA256SUMS`. When Ubuntu has published a new image, it's downloaded and the template is rebuilt from it; otherwise nothing changes.
- `recreate`: delete and rebuild the template on every run.
- `absent`: delete the template and its image.

Use `latest` for the template new VMs are built from (`proxmox_vm.template_id`), and `present` for an older, deprecated one until no VM definition uses it; then set it to `absent`.

Container images in `proxmox_container_imgs` are `present` (the default) or `absent`. A new image version has a new file name, so add it as a new entry and set the old one to `absent` to remove it from the node.

To setup the cloud images and templates on the proxmox hosts, run the following command. By default this will run against all Proxmox hosts
```bash
    ansible-playbook playbooks/proxmox/pve_hosts_templates.yaml
```

To see the available template images, run the following command on the proxmox host.
```bash
    pveam available
```

## Prerequisites
To use password authentication to the proxmox server, `sshpass` needs to be installed on the local machine. To install `sshpass` on Ubuntu, run the following command:

```bash
sudo apt install sshpass
```

## Proxmox VMs Ansible Configuration
VM configurations is specified in the `inventories/home/proxmox_vms/` folder, the `inventories/home/proxmox_containers/` folder, and the individual files for each VM in the `inventories/home/host_vars/` folder.

### Adding VMs
Run the following command to create and configure the VMs and containers on the proxmox hosts. This runs against all the hosts in the `proxmox_nodes` group.

```bash
    ansible-playbook playbooks/proxmox/proxmox_vms_add.yaml
```

To only add a specific VM or container, run the following command. The `pihole` and `proxmox_nodes` groups need to be specified to properly run the configuraiton. The `VM Name` should be replaced with the ansible name of the VM.

```bash
    ansible-playbook playbooks/proxmox/proxmox_vms_add.yaml --limit=pihole:proxmox_nodes:[VM Name]:
```

### Appliance VMs (Home Assistant OS)
Some VMs boot from a prebuilt image rather than the cloud-init template. Home Assistant OS is one: it has no cloud-init or SSH, so it isn't an Ansible host. These VMs are listed in `proxmox_appliance_vms` in `inventories/home/group_vars/proxmox_nodes.yaml`, and `proxmox_vms_add.yaml` creates and starts each one if it doesn't exist yet.

```bash
    ansible-playbook playbooks/proxmox/proxmox_vms_add.yaml --limit=pihole:proxmox_nodes
```

The static address (`network`) and root SSH keys (`ssh_keys`) are set before first boot. After importing the disk, the playbook mounts the image's overlay partition (`hassos-overlay`) on the node and writes a NetworkManager profile and `/root/.ssh/authorized_keys` to it. Home Assistant OS uses that partition for its network profiles and root's SSH folder, so the VM comes up on its static address without running DHCP. This relies on how the image is laid out rather than on a documented feature: the documented `CONFIG` import runs only after the network is already up on DHCP. These settings only apply when the VM is created, so later changes don't change an existing VM. Keep the address outside the router's DHCP range. The playbook waits until Home Assistant answers on that address.

With keys set, the OS itself is reachable for debugging with `ssh root@homeassistant.home.stechsolutions.ca -p 22222` (keys only). This is the host OS, not the Home Assistant SSH add-on. Like the other VMs, its host key (port 22222) is added to `known_hosts_ansible` for the IP, short name and full name. This runs on every run, so it also covers a VM made before this was added, and a rebuild replaces the old key.

USB devices (Zigbee, Z-Wave, Thread radios) go in the entry's `usb` list and are applied on every run, without a restart. Find the ID with `lsusb` on the node and add `host=<vendor>:<product>`, or `host=<bus>-<port>` when two devices share an ID (common with Zigbee sticks).

Configuration and HTTPS access are covered in [homeassistant.md](homeassistant.md). After creation, run `playbooks/homeassistant/homeassistant_config.yaml`, which does the onboarding. Home Assistant listens on port 80 (`http_port`), its default under the Supervisor since 2026; port 8123 only shows the Supervisor's setup page while Core installs. First boot takes a few minutes. Proxmox's daily backup job already covers the VM (`all: true`).

### Adding VM disks and PCI devices
To add virtual and passthrough disks, or PCI devices, on the VMs, update the VM configuration as required and run the following command. This runs against all the hosts in the `proxmox_nodes` group. Currently only VMs are supported, not containers with disks.

```bash
    ansible-playbook playbooks/proxmox/proxmox_vms_add_disks_and_pci.yaml
```
To add disks for a specific VM, use host limits. This can be limitied to a specific proxmox node and VM. The `VM Name` should be replaced with the ansible name of the VM.

```bash
    ansible-playbook playbooks/proxmox/proxmox_vms_add_disks_and_pci.yaml --limit=pve3.home.stechsolutions.ca:[VM Name]:
```

### Removing VMs
To remove the VMs or containers on the proxmox hosts, set the `state` variable for the VM to absent and run the following command. This is run against all the hosts in the `proxmox_nodes` group so the VM state (`absent`) needs to be properly set in the appropriate `inventories/<inventory>/proxmox_vms/` file, or `inventories/<inventory>/proxmox_containers/` file.

```bash
    ansible-playbook playbooks/proxmox/proxmox_vms_remove.yaml
```

## Backup health checks
The daily backup job (`backup-daily`) runs `/usr/local/bin/vzdump-hook-script.py` from [cmbcbe/proxmox_backup_healthchecks](https://github.com/cmbcbe/proxmox_backup_healthchecks) at each backup phase. It creates and pings checks in the "Proxmox Backups" project on `hc.stechsolutions.ca`: one for the host (`job__<node>...`) and one per guest. The repo has no releases, so the role pins a commit (`proxmox_backup_healthchecks_version` in `roles/proxmox/vars/main.yaml`). Update it with:

```bash
ansible-playbook playbooks/proxmox/pve_hosts.yaml --limit=<pve host> --tags=proxmox.pve.backup.healthchecks
```

Since `5dd0506`, a Healthchecks error is only a warning: the backup still runs and the missed ping shows as a DOWN check. That commit also dropped the node name from guest check slugs, so after moving to it, delete the old guest checks in Healthchecks once the first backup has run.
