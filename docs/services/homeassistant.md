# Home Assistant

Home Assistant OS runs as VM 356 on pve3; see the "Appliance VMs" section of [proxmox.md](proxmox.md) for how the VM is created.

| | |
|---|---|
| Web (HTTPS, through Traefik on docker-02) | `https://ha.home.stechsolutions.ca` |
| Web (direct, plain HTTP) | `http://homeassistant.home.stechsolutions.ca` (10.10.1.29, port 80) |
| OS root SSH (keys only) | `ssh -p 22222 root@homeassistant.home.stechsolutions.ca` |
| Config repo | [nstoik/homeassistant-config](https://github.com/nstoik/homeassistant-config) (private) |

## Configuration from git

Automations, scripts, packages and dashboards live in the config repo. Deploy them with:

```bash
ansible-playbook playbooks/homeassistant_config.yaml
```

Home Assistant OS has no Python, so the playbook runs on the controller:
1. It clones the config repo and builds `secrets.yaml` from `secret_homeassistant_secrets` in the vault (a mapping of name to value for the repo's `!secret` names).
2. It copies the managed paths (`configuration.yaml`, `secrets.yaml`, `automations/`, `scripts/`, `packages/`, `dashboards/`, `themes/`) to the VM over SSH. `files/homeassistant/apply_config.sh` swaps in only what changed.
3. It runs `ha core check`. If the check fails, the previous files are put back and the playbook fails, so Home Assistant keeps running on the old config.
4. If only `automations/`, `scripts/` or `dashboards/` changed, it reloads (REST API, needs `secret_homeassistant_api_token`, a long-lived access token from your HA profile > Security). Otherwise, or without a token, it restarts Home Assistant.

Everything else in the config dir stays Home Assistant's: `.storage` (integrations, devices, users), the database, and the UI's own `automations.yaml`, `scripts.yaml` and `scenes.yaml`.

## HTTPS and the reverse proxy

`files/traefik/dynamic/homeassistant.yaml` routes `ha.home.stechsolutions.ca` to the VM (deployed to docker-02's Traefik by `docker_compose.yaml`). Home Assistant rejects proxied requests (HTTP 400) until Traefik is a trusted proxy.

Since 2026, Home Assistant keeps its HTTP server settings in its own storage, so this can't be in the config repo: an `http:` block in `configuration.yaml` is imported once and then ignored, with a repair warning. Set it once in the UI under **Settings > System > Network**:

- **Use X-Forwarded-For:** on
- **Trusted proxies:** `10.10.5.27` (docker-02; Home Assistant sees Traefik's requests from this address)

Applying restarts Home Assistant with the settings on trial. Confirm them within 5 minutes, or it reverts to the previous ones.
