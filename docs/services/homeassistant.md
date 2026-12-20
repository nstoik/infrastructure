# Home Assistant

Home Assistant OS runs as VM 356 on pve3; see the "Appliance VMs" section of [proxmox.md](proxmox.md) for how the VM is created.

| | |
|---|---|
| Web (HTTPS, through Traefik on docker-02) | `https://ha.home.stechsolutions.ca` |
| Web (direct, plain HTTP) | `http://homeassistant.home.stechsolutions.ca` (10.10.1.29, port 80) |
| OS root SSH (keys only) | `ssh -p 22222 root@homeassistant.home.stechsolutions.ca` |
| Config repo | [nstoik/homeassistant-config](https://github.com/nstoik/homeassistant-config) (private) |

## Initial setup

`playbooks/homeassistant/homeassistant_config.yaml` sets Home Assistant up first (tag `homeassistant.setup`), then deploys the config repo (tag `homeassistant.config`). The setup runs `files/homeassistant/setup.py` on the controller with Ansible's Python (it needs `aiohttp`; see [SETUP.md](../SETUP.md)). It talks to Home Assistant's own APIs through an SSH tunnel to the VM, so the owner password never crosses the network in plain HTTP, and it only changes what differs, so reruns change nothing:

1. **Owner account:** on a fresh install it does the onboarding, creating the owner from `homeassistant_owner` (`playbooks/homeassistant/vars/homeassistant.yaml`) with `secret_homeassistant_owner_password`. Once onboarded, it logs in as the owner instead, so the vault password must stay the owner's real password.
2. **General settings and analytics:** name, time zone, country, currency, units and language from `homeassistant_core_config`, plus the home location from `secret_homeassistant_location` (required); analytics from `homeassistant_analytics`.
3. **Reverse proxy:** turns on X-Forwarded-For and trusts `homeassistant_http.trusted_proxies` (see [HTTPS and the reverse proxy](#https-and-the-reverse-proxy)).

It logs out (revokes its login) before exiting, so no long-lived token is needed or left behind. Integrations, devices and users beyond the owner are still set up in the UI.

## Configuration from git

Automations, scripts, packages and dashboards live in the config repo. Deploy them with:

```bash
ansible-playbook playbooks/homeassistant/homeassistant_config.yaml
```

Home Assistant OS has no Python, so the playbook runs on the controller. It connects with SSH as root on port 22222 and only trusts the host key that `proxmox_vms_add.yaml` adds to `known_hosts_ansible`. If it fails with "Host key verification failed", run that playbook first.

1. It clones the config repo and builds `secrets.yaml` from `secret_homeassistant_secrets` in the vault (a mapping of name to value for the repo's `!secret` names).
2. It creates the floors, areas and labels listed in the repo's `registry/areas.yaml` that Home Assistant doesn't have yet. These live in Home Assistant's registry, not YAML, so it goes through the API, logged in as the owner. An existing one (matched by name, ignoring case and spaces) is never renamed or deleted; an existing area with no floor gets the floor from the file, but one already on a floor stays there. Rename, move or delete in the UI.
3. It copies the managed paths (`configuration.yaml`, `secrets.yaml`, `automations/`, `scripts/`, `packages/`, `dashboards/`, `themes/`) to the VM over SSH. `files/homeassistant/apply_config.sh` swaps in only what changed.
4. It runs `ha core check`. If the check fails, the previous files are put back and the playbook fails, so Home Assistant keeps running on the old config.
5. If only `automations/`, `scripts/` or `dashboards/` changed, it reloads them (logged in as the owner, like the setup). Otherwise it restarts Home Assistant and waits until it has fully started.

Everything else in the config dir stays Home Assistant's: `.storage` (integrations, devices, users), the database, and the UI's own `automations.yaml`, `scripts.yaml` and `scenes.yaml`.

## HTTPS and the reverse proxy

`files/traefik/dynamic/homeassistant.yaml` routes `ha.home.stechsolutions.ca` to the VM (deployed to docker-02's Traefik by `docker_compose.yaml`). Home Assistant rejects proxied requests (HTTP 400) until Traefik is a trusted proxy.

Since 2026, Home Assistant keeps its HTTP server settings in its own storage (**Settings > System > Network**), so they can't be in the config repo: an `http:` block in `configuration.yaml` is imported once and then ignored, with a repair warning. The setup sets them through Home Assistant's API instead, from `homeassistant_http`:

- **Use X-Forwarded-For:** on
- **Trusted proxies:** `10.10.5.27` (docker-02; Home Assistant sees Traefik's requests from this address)

Changing them restarts Home Assistant with the new settings on trial; the setup waits for it to come back and confirms them in the same run (its tunnel is to the OS, so it isn't cut off by the restart). If Home Assistant can't start with them, or the confirm never arrives, it reverts to the previous settings by itself after 5 minutes, and the playbook fails.
