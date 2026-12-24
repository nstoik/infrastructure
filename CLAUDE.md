# CLAUDE.md

## What This Repository Does

Ansible-based infrastructure-as-code managing a homelab (`home` inventory), personal workstations (`workstations` inventory), and client sites (e.g., `client_welca`) across Proxmox VMs, Docker hosts, Raspberry Pis, DigitalOcean cloud instances, and WSL desktops/laptops.

## Common Commands

```bash
# Environment setup (required before running playbooks)
source scripts/setenv.sh                      # Load .env into shell
source scripts/select-inventory.sh home       # Set inventory + vault identity (must be sourced, not executed)

# Vault operations
ansible-vault edit inventories/home/group_vars/all/vault.yaml
# Encrypt with the correct vault ID label (must match the inventory name)
ansible-vault encrypt inventories/<inventory>/group_vars/all/vault.yaml --vault-id <inventory>@./vault_pass_<inventory>.txt --encrypt-vault-id <inventory>
```

## Architecture: How It All Fits Together

### Inventory → Vault → Playbook flow

Each inventory's vault lives at `inventories/<name>/group_vars/all/vault.yaml`. Ansible auto-loads all `group_vars/all/` files for every play, so vault variables (prefixed `secret_*`) are available before connection or become credentials are resolved — no `vars_files` needed in playbooks. Other variables follow role-name prefixes: `docker_*`, `fileserver_*`, `base_*`.

### Role enablement pattern

Roles in `hosts_configure.yaml` are conditionally imported based on a `<role>_setup: true` flag in host_vars. Roles are **not** applied unless explicitly opted in:
```yaml
- name: Import docker role
  ansible.builtin.import_role:
    name: docker
  when:
    hostvars[inventory_hostname].docker_setup is defined and
    hostvars[inventory_hostname].docker_setup is true
```

### Multi-inventory support

- Default inventory: `inventories/home` (set in `ansible.cfg`)
- Switch inventory: `source scripts/select-inventory.sh <name>` — sets `ANSIBLE_INVENTORY` and `ANSIBLE_VAULT_IDENTITY_LIST`
- Each inventory has an independent vault at `inventories/<name>/group_vars/all/vault.yaml` with a matching vault ID label (e.g., `home@./vault_pass.txt`)
- Vault files are AES-256 encrypted and safe to commit; only password files (`vault_pass*.txt`) are gitignored

### Monitoring & logging

- **Metrics**: `prometheus-node-exporter` (apt, host-level) on every host → Prometheus on docker-02 → Grafana.
- **Logs**: **Grafana Alloy** (host-level, installed by the base role via `base_alloy_setup`) ships log files defined in `base_alloy_log_sources` to **Loki** (a container on docker-02) → queried in Grafana via the auto-provisioned Loki datasource. Alloy is host-level (a systemd service, like node_exporter) rather than a container, so it reads logs directly and generalizes to any host type. Traefik `access.log` is the first source; it is filtered (in the Traefik static config) and rotated via the docker role's `docker_logrotate_configs`.

### Homepages

`files/homepage_media/` is the public page at media.stechsolutions.ca; `files/homepage/` is the internal dashboard.

### Vault security

Git hooks installed by `./scripts/git-init.sh` block unencrypted vault files: a pre-commit hook checks staged vault files, and a pre-push hook checks every commit about to be pushed. Run `./scripts/git-init.sh` once after cloning, and again whenever it changes (installed hooks don't update themselves). The repo is public: a pushed plaintext vault means rotating every secret in it.

## Key Playbooks

| Playbook | Purpose |
|---|---|
| `playbooks/hosts_configure.yaml` | Main: configures all hosts using conditional role imports |
| `playbooks/docker_compose.yaml` | Deploy/update Docker Compose services |
| `playbooks/proxmox/pve_hosts.yaml` | Configure Proxmox PVE nodes |
| `playbooks/proxmox/pbs_hosts.yaml` | Configure Proxmox Backup Server |
| `playbooks/proxmox/proxmox_vms_add.yaml` | Create/configure VMs and LXC containers |
| `playbooks/cloud_hosts/create_host.yaml` | Provision DigitalOcean droplets |
| `playbooks/audiobooks/audiobooks_config.yaml` | Configure Chaptarr (naming, profiles, download client, connections), its Prowlarr app and the Audiobookshelf libraries through their APIs |
| `playbooks/homeassistant/homeassistant_config.yaml` | Set up Home Assistant (owner, settings, trusted proxy) and deploy its config repo to the Home Assistant OS VM |

## Documentation

- [docs/SETUP.md](docs/SETUP.md) — initial setup, vault config, dependencies
- [docs/INVENTORIES.md](docs/INVENTORIES.md) — inventory structure, adding new inventories/hosts
- [docs/USAGE.md](docs/USAGE.md) — playbook usage and examples
- [docs/TAGS.md](docs/TAGS.md) — complete tag reference (tags follow `role` and `role.subtask`)
- [docs/MANUAL_CONFIG.md](docs/MANUAL_CONFIG.md) — steps that require manual post-deploy work
- [docs/services/proxmox.md](docs/services/proxmox.md) — Proxmox bootstrapping and VM management
- [docs/services/cloud_hosts.md](docs/services/cloud_hosts.md) — DigitalOcean cloud host setup
- [docs/services/homeassistant.md](docs/services/homeassistant.md) — Home Assistant initial setup, config deploys and the HTTPS route
