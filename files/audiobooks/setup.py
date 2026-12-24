"""Configure Chaptarr, its Prowlarr app and the Audiobookshelf libraries.

Run on the Ansible controller by playbooks/audiobooks/audiobooks_config.yaml,
with only the standard library. It talks to each app's API over HTTPS through
Traefik, with the app's API key.

Parameters arrive as JSON on stdin, so secrets never appear on a command
line. The last line printed is a JSON summary: {"changed": [...]}. Nothing
secret is printed: API error messages are reduced to the field name and the
message, without the value that was sent.

What it does (each part only changes what differs, so a rerun is a no-op):
  Audiobookshelf (first, as Chaptarr's connection test needs a library
  there; skipped when no API key is given)
    - Libraries that don't exist yet, matched by name
  Chaptarr
    - Login user (only if it has none yet and a password is given)
    - Naming and media management settings
    - Metadata profile settings
    - Root folders that don't exist yet (existing ones are left alone)
    - Download clients and notifications, matched by name: created if
      missing, updated if a non-secret setting differs. Secrets are sent on
      create and update but can't be compared, because Chaptarr masks them.
  Prowlarr
    - The application that syncs indexers to Chaptarr, matched by its
      Chaptarr URL

With "check": true it reports what it would change and changes nothing.
"""

import json
import sys
import time
import urllib.error
import urllib.request

P = json.load(sys.stdin)
CHECK = bool(P.get("check"))
# How the *arr apps return a secret field (password, API key, token): its value
# can't be compared, so it's only set when the provider is created
MASKED = "********"

changed: list[str] = []


class SetupError(Exception):
    pass


def log(msg: str) -> None:
    print(msg, flush=True)


def note(item: str) -> None:
    changed.append(("would change: " if CHECK else "") + item)


def error_detail(body: bytes) -> str:
    """The API's error message, without any value that was sent back."""
    try:
        data = json.loads(body)
    except ValueError:
        return body.decode(errors="replace")[:200]
    if isinstance(data, list):
        return "; ".join(
            f"{e.get('propertyName') or 'error'}: {e.get('errorMessage')}" for e in data if isinstance(e, dict)
        )
    if isinstance(data, dict):
        return str(data.get("message") or data.get("error") or "")[:200]
    return ""


class Api:
    def __init__(self, name: str, url: str, headers: dict):
        self.name = name
        self.url = url.rstrip("/")
        self.headers = {"Accept": "application/json", "Content-Type": "application/json", **headers}

    def call(self, method: str, path: str, body=None):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.url + path, data=data, method=method, headers=self.headers)
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as err:
            raise SetupError(f"{self.name}: {method} {path}: HTTP {err.code} {error_detail(err.read())}") from None
        except (urllib.error.URLError, TimeoutError) as err:
            raise SetupError(f"{self.name}: {method} {path}: {err}") from None
        return json.loads(raw) if raw.strip() else None

    def get(self, path: str):
        return self.call("GET", path)

    def write(self, method: str, path: str, body):
        if not CHECK:
            return self.call(method, path, body)
        return None

    def wait(self, path: str, timeout: int = 180) -> None:
        """Wait for the app to answer (a fresh container migrates its database first)."""
        deadline = time.monotonic() + timeout
        while True:
            try:
                self.get(path)
                return
            except SetupError as err:
                if time.monotonic() > deadline:
                    raise SetupError(f"{self.name} didn't answer within {timeout}s: {err}") from None
            time.sleep(5)


def diff_keys(current: dict, want: dict) -> list[str]:
    return sorted(k for k, v in want.items() if current.get(k) != v)


def sync_settings(api: Api, path: str, want: dict, label: str) -> None:
    """A settings singleton such as /config/naming: PUT the merged values if any differ."""
    if not want:
        return
    current = api.get(path)
    keys = diff_keys(current, want)
    if keys:
        api.write("PUT", f"{path}/{current['id']}", {**current, **want})
        note(f"{label}: " + ", ".join(keys))


def sync_login(api: Api, login: dict) -> None:
    """Create the Forms login if Chaptarr has no user yet. An existing user is left alone."""
    if not login or not login.get("password"):
        return
    current = api.get("/config/host")
    if current.get("username"):
        return
    body = {
        **current,
        "authenticationMethod": "forms",
        "authenticationRequired": "enabled",
        "username": login["username"],
        "password": login["password"],
        "passwordConfirmation": login["password"],
    }
    api.write("PUT", f"/config/host/{current['id']}", body)
    note(f"login: created user {login['username']}")


def sync_profiles(api: Api, path: str, want: list, label: str) -> None:
    current = {p["name"]: p for p in api.get(path)}
    for item in want:
        profile = current.get(item["name"])
        if profile is None:
            raise SetupError(f"{label} {item['name']!r} doesn't exist in {api.name}")
        keys = diff_keys(profile, item)
        if keys:
            api.write("PUT", f"{path}/{profile['id']}", {**profile, **item})
            note(f"{label} {item['name']}: " + ", ".join(keys))


def sync_root_folders(api: Api, want: list) -> None:
    existing = {f["path"].rstrip("/") for f in api.get("/rootfolder")}
    missing = [item for item in want if item["path"].rstrip("/") not in existing]
    if not missing:
        return
    quality = {p["name"]: p["id"] for p in api.get("/qualityprofile")}
    metadata = {p["name"]: p["id"] for p in api.get("/metadataprofile")}
    for item in missing:
        kind = item["type"]  # audiobook or ebook
        try:
            quality_id = quality[item["quality_profile"]]
            metadata_id = metadata[item["metadata_profile"]]
        except KeyError as err:
            raise SetupError(f"root folder {item['path']}: no profile named {err}") from None
        # Monitor new and existing books: none, so adding an author fetches nothing
        settings = {
            "qualityProfileId": quality_id,
            "metadataProfileId": metadata_id,
            "monitored": True,
            "monitorExisting": 2,
            "monitorExistingMode": "none",
            "monitorNewItems": "none",
            "tags": [],
        }
        body = {
            "name": item["name"],
            "path": item["path"],
            "folderType": 1 if kind == "audiobook" else 2,
            kind: settings,
        }
        api.write("POST", "/rootfolder", body)
        note(f"root folder {item['path']}")


def provider_body(base: dict, item: dict) -> dict:
    """Build a provider (download client, notification, Prowlarr app) from its schema or current state."""
    body = dict(base)
    body.pop("presets", None)
    body.update(item.get("settings", {}))
    body["name"] = item["name"]
    want_fields = item.get("fields", {})
    fields = []
    for field in body["fields"]:
        field = dict(field)
        if field["name"] in want_fields:
            field["value"] = want_fields[field["name"]]
        fields.append(field)
    body["fields"] = fields
    return body


def provider_diff(current: dict, item: dict) -> list[str]:
    keys = diff_keys(current, item.get("settings", {}))
    values = {f["name"]: f.get("value") for f in current["fields"]}
    for name, value in item.get("fields", {}).items():
        if values.get(name) not in (MASKED, value):
            keys.append(name)
    return keys


def sync_providers(api: Api, path: str, want: list, label: str, match_field: str | None = None) -> None:
    current = api.get(path)
    schemas = None
    for item in want:
        if match_field:
            target = item["fields"][match_field]
            found = [p for p in current if any(f["name"] == match_field and f.get("value") == target for f in p["fields"])]
        else:
            found = [p for p in current if p["name"] == item["name"]]
        if not found:
            if schemas is None:
                schemas = api.get(f"{path}/schema")
            schema = next((s for s in schemas if s["implementation"] == item["implementation"]), None)
            if schema is None:
                raise SetupError(f"{api.name} has no {label} type {item['implementation']}")
            api.write("POST", path, provider_body(schema, item))
            note(f"{label} {item['name']}: created")
            continue
        provider = found[0]
        keys = provider_diff(provider, item) + (["name"] if provider["name"] != item["name"] else [])
        if keys:
            api.write("PUT", f"{path}/{provider['id']}", provider_body(provider, item))
            note(f"{label} {item['name']}: " + ", ".join(keys))


def sync_libraries(api: Api, want: list) -> None:
    existing = {lib["name"] for lib in api.get("/api/libraries")["libraries"]}
    for item in want:
        if item["name"] in existing:
            continue
        body = {
            "name": item["name"],
            "folders": [{"fullPath": path} for path in item["folders"]],
            "mediaType": item.get("media_type", "book"),
            "provider": item["provider"],
        }
        api.write("POST", "/api/libraries", body)
        note(f"Audiobookshelf library {item['name']}")


def run() -> None:
    # Audiobookshelf first: Chaptarr's connection test needs a library there.
    # Without its API key, everything that needs Audiobookshelf is skipped.
    abs_p = P.get("audiobookshelf") or {}
    notifications = list(P["chaptarr"].get("notifications", []))
    if abs_p.get("api_key"):
        abs_api = Api("Audiobookshelf", abs_p["url"], {"Authorization": f"Bearer {abs_p['api_key']}"})
        sync_libraries(abs_api, abs_p.get("libraries", []))
        if abs_p.get("notification"):
            notifications.append(abs_p["notification"])
    else:
        log("Audiobookshelf: no API key in the vault yet, so its libraries and Chaptarr connection were skipped")

    chaptarr_p = P["chaptarr"]
    chaptarr = Api("Chaptarr", chaptarr_p["url"] + "/api/v1", {"X-Api-Key": chaptarr_p["api_key"]})
    chaptarr.wait("/system/status")
    sync_login(chaptarr, chaptarr_p.get("login"))
    sync_settings(chaptarr, "/config/naming", chaptarr_p.get("naming", {}), "naming")
    sync_settings(chaptarr, "/config/mediamanagement", chaptarr_p.get("media_management", {}), "media management")
    sync_profiles(chaptarr, "/metadataprofile", chaptarr_p.get("metadata_profiles", []), "metadata profile")
    sync_root_folders(chaptarr, chaptarr_p.get("root_folders", []))
    sync_providers(chaptarr, "/downloadclient", chaptarr_p.get("download_clients", []), "download client")
    sync_providers(chaptarr, "/notification", notifications, "connection")

    prowlarr_p = P.get("prowlarr")
    if prowlarr_p:
        prowlarr = Api("Prowlarr", prowlarr_p["url"] + "/api/v1", {"X-Api-Key": prowlarr_p["api_key"]})
        sync_providers(prowlarr, "/applications", prowlarr_p.get("applications", []), "Prowlarr app", "baseUrl")


def main() -> int:
    try:
        run()
    except SetupError as err:
        log(f"ERROR: {err}")
        print(json.dumps({"changed": changed}))
        return 1
    for item in changed:
        log(f"changed: {item}")
    print(json.dumps({"changed": changed}))
    return 0


sys.exit(main())
