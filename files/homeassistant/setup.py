"""Set up and manage Home Assistant through its own APIs.

Run on the Ansible controller by playbooks/homeassistant/homeassistant_config.yaml, with
the controller's Python (aiohttp is injected into the ansible-core pipx venv;
see docs/SETUP.md). Home Assistant OS has no Python, so this can't run on the
VM itself.

It reaches Home Assistant through an SSH tunnel to the VM: ssh forwards a
Unix socket in a private temp folder to 127.0.0.1:<port> on the VM, so the
owner password never crosses the network in plain HTTP and no other local
user can use the tunnel. The tunnel is to the OS, not the Home Assistant
container, so it survives Home Assistant restarting.

Parameters arrive as JSON on stdin, so secrets never appear on a command
line. The last line printed is a JSON summary: {"changed": [...]}. Nothing
secret is printed.

Actions:
  setup   Onboard the owner if Home Assistant isn't onboarded yet (otherwise
          log in as the owner), finish any remaining onboarding steps, apply
          the general settings and analytics choices, and trust the reverse
          proxy. Trusting the proxy restarts Home Assistant with the new
          settings on trial; the script waits for it to come back and
          confirms them. Each part only changes what differs, so a rerun is a
          no-op.
  reload  Log in and reload all YAML configuration (homeassistant.reload_all).
  wait    Wait until Home Assistant has fully started (after a restart).
  registry
          Log in and create the floors, areas and labels from the config
          repo's registry/areas.yaml that Home Assistant doesn't have yet,
          and put existing areas that have no floor on the file's floor.
          Nothing is renamed or deleted, and an area already on a floor
          stays there.

Logins are revoked before exiting, so runs don't pile up refresh tokens.
"""

import asyncio
import contextlib
import ipaddress
import json
import os
import subprocess
import sys
import tempfile
import time

try:
    import aiohttp
except ImportError:
    msg = "aiohttp is missing from Ansible's Python: pipx inject ansible-core aiohttp (see docs/SETUP.md)"
    print(f"ERROR: {msg}")
    print(json.dumps({"changed": [], "error": msg}))
    sys.exit(1)

P = json.load(sys.stdin)
# The Host Home Assistant sees; requests go through the tunnel's socket
URL = f"http://127.0.0.1:{P['port']}"
CLIENT_ID = URL + "/"
REDIRECT_URI = URL + "/?auth_callback=1"
# Metadata fields in http/config's configs, not settings
HTTP_META = ("created_at", "error", "error_message")

changed: list[str] = []
# Every login made, revoked before exiting
logins: list[dict] = []


def log(msg: str) -> None:
    print(msg, flush=True)


class SetupError(Exception):
    pass


@contextlib.contextmanager
def ssh_tunnel(timeout: int = 30):
    """Forward a private Unix socket to Home Assistant on the VM; yield its path."""
    with tempfile.TemporaryDirectory(prefix="homeassistant-") as tmp:
        sock = os.path.join(tmp, "ha.sock")
        ssh, *args = P["ssh_args"]
        # ssh uses the first value it gets for an option, so these win over
        # the shared args: a tunnel of its own, not the playbook's shared
        # connection, and fail if the forward can't be set up.
        cmd = [ssh, "-N", "-o", "ControlMaster=no", "-o", "ControlPath=none",
               "-o", "ExitOnForwardFailure=yes",
               "-L", f"{sock}:127.0.0.1:{P['port']}", *args]
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.PIPE, text=True)
        try:
            deadline = time.monotonic() + timeout
            while not os.path.exists(sock):
                if proc.poll() is not None:
                    err = proc.stderr.read().strip() or f"ssh exited with {proc.returncode}"
                    raise SetupError(f"the SSH tunnel failed: {err}")
                if time.monotonic() > deadline:
                    raise SetupError(f"the SSH tunnel didn't come up within {timeout}s")
                time.sleep(0.2)
            yield sock
        finally:
            proc.terminate()
            proc.wait()


async def poll(check, timeout: int, interval: float, failure: str) -> None:
    """Await check() every interval seconds until it's true, or fail after timeout."""
    deadline = time.monotonic() + timeout
    while not await check():
        if time.monotonic() > deadline:
            raise SetupError(f"{failure} within {timeout}s")
        await asyncio.sleep(interval)


async def answers(session: aiohttp.ClientSession) -> bool:
    """Whether the frontend is served (/manifest.json answers 200)."""
    try:
        async with session.get(f"{URL}/manifest.json") as resp:
            return resp.status == 200
    except aiohttp.ClientError:
        return False


async def wait_until_up(session: aiohttp.ClientSession) -> None:
    """Wait until the frontend is served, which means onboarding is set up too.

    The frontend depends on onboarding, so once /manifest.json answers,
    /api/onboarding answers if (and only if) onboarding isn't finished.
    """
    await poll(lambda: answers(session), 600, 5, f"Home Assistant didn't answer at {URL}")


async def wait_until_down(session: aiohttp.ClientSession) -> None:
    """Wait until the web server stops answering, so the old instance is gone."""

    async def down() -> bool:
        return not await answers(session)

    await poll(down, 120, 1, "Home Assistant didn't stop to restart")


async def onboarding_steps(session: aiohttp.ClientSession) -> list:
    """Return the onboarding steps; empty once onboarding is finished (404)."""
    async with session.get(f"{URL}/api/onboarding") as resp:
        if resp.status == 404:
            return []
        if resp.status != 200:
            raise SetupError(f"reading the onboarding state failed: HTTP {resp.status}")
        return await resp.json()


async def token_from_code(session: aiohttp.ClientSession, code: str) -> dict:
    data = {"grant_type": "authorization_code", "code": code, "client_id": CLIENT_ID}
    async with session.post(f"{URL}/auth/token", data=data) as resp:
        if resp.status != 200:
            raise SetupError(f"token exchange failed: HTTP {resp.status}")
        return await resp.json()


async def onboard_owner(session: aiohttp.ClientSession) -> dict:
    owner = P["owner"]
    body = {
        "name": owner["name"],
        "username": owner["username"],
        "password": owner["password"],
        "language": owner["language"],
        "client_id": CLIENT_ID,
    }
    async with session.post(f"{URL}/api/onboarding/users", json=body) as resp:
        if resp.status != 200:
            raise SetupError(f"creating the owner failed: HTTP {resp.status} {await resp.text()}")
        code = (await resp.json())["auth_code"]
    changed.append(f"onboarding: created owner {owner['username']}")
    tokens = await token_from_code(session, code)
    logins.append(tokens)
    return tokens


async def log_in(session: aiohttp.ClientSession) -> dict:
    owner = P["owner"]
    start = {
        "client_id": CLIENT_ID,
        "handler": ["homeassistant", None],
        "redirect_uri": REDIRECT_URI,
    }
    async with session.post(f"{URL}/auth/login_flow", json=start) as resp:
        flow = await resp.json()
    step = {
        "client_id": CLIENT_ID,
        "username": owner["username"],
        "password": owner["password"],
    }
    async with session.post(f"{URL}/auth/login_flow/{flow['flow_id']}", json=step) as resp:
        result = await resp.json()
    if result.get("type") != "create_entry":
        raise SetupError(
            f"logging in as {owner['username']} failed ({result.get('errors') or result.get('type')}); "
            "check the owner username and password in the vault"
        )
    tokens = await token_from_code(session, result["result"])
    logins.append(tokens)
    return tokens


async def revoke(session: aiohttp.ClientSession, tokens: dict | None) -> None:
    if tokens and tokens.get("refresh_token"):
        try:
            async with session.post(f"{URL}/auth/revoke", data={"token": tokens["refresh_token"]}):
                pass
        except aiohttp.ClientError:
            pass


class WS:
    """Minimal Home Assistant websocket client."""

    def __init__(self, session: aiohttp.ClientSession, access_token: str):
        self.session = session
        self.access_token = access_token
        self.next_id = 1

    async def __aenter__(self):
        self.ws = await self.session.ws_connect(f"{URL}/api/websocket")
        await self.ws.receive_json()  # auth_required
        await self.ws.send_json({"type": "auth", "access_token": self.access_token})
        msg = await self.ws.receive_json()
        if msg["type"] != "auth_ok":
            raise SetupError(f"websocket auth failed: {msg['type']}")
        return self

    async def __aexit__(self, *exc):
        await self.ws.close()

    async def call(self, type_: str, **data):
        msg_id, self.next_id = self.next_id, self.next_id + 1
        await self.ws.send_json({"id": msg_id, "type": type_, **data})
        while True:
            msg = await self.ws.receive_json()
            if msg.get("id") == msg_id:
                break
        if not msg.get("success"):
            raise SetupError(f"{type_} failed: {msg.get('error')}")
        return msg.get("result")


def bearer(tokens: dict) -> dict:
    return {"Authorization": f"Bearer {tokens['access_token']}"}


async def finish_onboarding(session, tokens, steps) -> None:
    """Mark the onboarding steps after the owner as done."""
    pending = [s["step"] for s in steps if not s["done"] and s["step"] != "user"]
    for step in ("core_config", "analytics", "integration"):
        if step not in pending:
            continue
        body = {"client_id": CLIENT_ID, "redirect_uri": REDIRECT_URI} if step == "integration" else None
        async with session.post(f"{URL}/api/onboarding/{step}", json=body, headers=bearer(tokens)) as resp:
            if resp.status != 200:
                raise SetupError(f"onboarding step {step} failed: HTTP {resp.status}")
        changed.append(f"onboarding: {step} done")


async def apply_core_config(ws: WS) -> None:
    current = await ws.call("get_config")
    diff = {}
    for key, value in P["core_config"].items():
        if key == "unit_system":
            # get_config returns the units, not the system's name
            is_metric = current["unit_system"]["length"] == "km"
            if (value == "metric") != is_metric:
                diff[key] = value
        elif current.get(key) != value:
            diff[key] = value
    if diff:
        await ws.call("config/core/update", **diff)
        changed.append("general settings: " + ", ".join(sorted(diff)))


async def apply_analytics(ws: WS) -> None:
    desired = P["analytics"]
    current = (await ws.call("analytics"))["preferences"]
    if any(current.get(k) != v for k, v in desired.items()):
        await ws.call("analytics/preferences", preferences=desired)
        changed.append("analytics preferences")


def proxies(values) -> list[str]:
    return sorted({str(ipaddress.ip_network(v, strict=False)) for v in values or []})


async def wait_until_running(ws: WS) -> None:
    """Wait until Home Assistant has finished starting.

    The frontend answers before every integration is loaded; until then some
    commands (analytics, for one) are still unknown.
    """

    async def running() -> bool:
        return (await ws.call("get_config"))["state"] == "RUNNING"

    await poll(running, 600, 5, "Home Assistant didn't finish starting")


async def apply_http(ws: WS) -> bool:
    """Trust the reverse proxy. Returns True if Home Assistant is restarting.

    Changing the settings restarts Home Assistant with them on trial (the
    "pending" config); they have to be promoted once it's back, or it reverts
    them after 5 minutes.
    """
    want = {
        "use_x_forwarded_for": P["http"]["use_x_forwarded_for"],
        "trusted_proxies": proxies(P["http"]["trusted_proxies"]),
    }

    def matches(conf: dict | None) -> bool:
        return bool(conf) and (
            bool(conf.get("use_x_forwarded_for")) == want["use_x_forwarded_for"]
            and proxies(conf.get("trusted_proxies")) == want["trusted_proxies"]
        )

    state = await ws.call("http/config")
    if matches(state["stable"]):
        return False
    pending = state.get("pending")
    if matches(pending) and pending.get("error"):
        # Tried already and Home Assistant fell back to the stable settings
        raise SetupError(f"the new HTTP settings failed to start: {pending.get('error_message')}")
    if state["active_config_type"] != "pending" or not matches(pending):
        conf = {k: v for k, v in state["stable"].items() if k not in HTTP_META} | want
        result = await ws.call("http/config/configure", config=conf)
        if not result.get("restart"):
            raise SetupError("Home Assistant didn't restart for the new HTTP settings")
        log("HTTP settings staged; waiting for Home Assistant to restart with them")
        return True
    await ws.call("http/config/promote")
    if not matches((await ws.call("http/config"))["stable"]):
        raise SetupError("promoting the HTTP settings didn't take effect")
    changed.append("HTTP: trusted proxies " + ", ".join(want["trusted_proxies"]))
    return False


def norm(name: str) -> str:
    """Match names the way Home Assistant's registries do (case and spaces ignored)."""
    return name.casefold().replace(" ", "")


async def apply_registry(ws: WS) -> None:
    """Create the missing floors, areas and labels, and fill in missing floors.

    Existing ones are never renamed or deleted, and an area that's already on
    a floor isn't moved.
    """
    reg = P["registry"]
    try:
        floors = [(f["name"], f.get("level"), list(f.get("areas") or [])) for f in reg.get("floors") or []]
        areas = [(a, name) for name, _, names in floors for a in names]
        areas += [(a, None) for a in reg.get("areas_outside") or []]
        labels = list(reg.get("labels") or [])
    except (AttributeError, KeyError, TypeError) as err:
        raise SetupError(f"registry/areas.yaml isn't in the expected shape: {err!r}") from err

    done: dict[str, list[str]] = {
        "floors created": [],
        "areas created": [],
        "floors set on areas": [],
        "labels created": [],
    }
    have_floors = {norm(f["name"]): f for f in await ws.call("config/floor_registry/list")}
    for name, level, _ in floors:
        if norm(name) not in have_floors:
            have_floors[norm(name)] = await ws.call("config/floor_registry/create", name=name, level=level)
            done["floors created"].append(name)

    have_areas = {norm(a["name"]): a for a in await ws.call("config/area_registry/list")}
    for name, floor in areas:
        floor_id = have_floors[norm(floor)]["floor_id"] if floor else None
        area = have_areas.get(norm(name))
        if area is None:
            extra = {"floor_id": floor_id} if floor_id else {}
            have_areas[norm(name)] = await ws.call("config/area_registry/create", name=name, **extra)
            done["areas created"].append(name)
        elif floor_id and not area.get("floor_id"):
            await ws.call("config/area_registry/update", area_id=area["area_id"], floor_id=floor_id)
            done["floors set on areas"].append(f"{area['name']} ({floor})")
        elif area.get("floor_id") != floor_id:
            log(f"left as is: area {area['name']} is on floor {area.get('floor_id')}, the file has {floor}")

    have_labels = {norm(lb["name"]) for lb in await ws.call("config/label_registry/list")}
    for name in labels:
        if norm(name) not in have_labels:
            await ws.call("config/label_registry/create", name=name)
            have_labels.add(norm(name))
            done["labels created"].append(name)

    for what, names in done.items():
        if names:
            changed.append(f"{what}: " + ", ".join(names))


@contextlib.asynccontextmanager
async def connect(session: aiohttp.ClientSession, onboard: bool = False):
    """Log in as the owner and yield a websocket once Home Assistant is fully started.

    With onboard, a fresh Home Assistant is onboarded first (creating the
    owner) and any remaining onboarding steps are finished.
    """
    await wait_until_up(session)
    steps = await onboarding_steps(session)
    if not any(s["step"] == "user" and not s["done"] for s in steps):
        tokens = await log_in(session)
    elif onboard:
        tokens = await onboard_owner(session)
        steps = await onboarding_steps(session)
    else:
        raise SetupError("Home Assistant isn't onboarded yet; run the setup first")
    if onboard:
        await finish_onboarding(session, tokens, steps)
    async with WS(session, tokens["access_token"]) as ws:
        await wait_until_running(ws)
        yield ws


async def setup(session: aiohttp.ClientSession) -> None:
    # Two passes at most: the second runs after Home Assistant restarts for
    # the HTTP settings, and confirms them.
    for _ in range(2):
        async with connect(session, onboard=True) as ws:
            await apply_core_config(ws)
            await apply_analytics(ws)
            # Last, since it may restart Home Assistant
            restarting = await apply_http(ws)
        if not restarting:
            return
        await wait_until_down(session)
    raise SetupError("the HTTP settings still weren't confirmed after the restart")


async def reload(session: aiohttp.ClientSession) -> None:
    async with connect(session) as ws:
        await ws.call("call_service", domain="homeassistant", service="reload_all")
    changed.append("reloaded YAML configuration")


async def registry(session: aiohttp.ClientSession) -> None:
    async with connect(session) as ws:
        await apply_registry(ws)


async def wait(session: aiohttp.ClientSession) -> None:
    async with connect(session):
        pass


async def run(sock: str) -> None:
    actions = {"setup": setup, "reload": reload, "registry": registry, "wait": wait}
    if P["action"] not in actions:
        raise SetupError(f"unknown action {P['action']}")
    async with aiohttp.ClientSession(connector=aiohttp.UnixConnector(path=sock)) as session:
        try:
            await actions[P["action"]](session)
        finally:
            for tokens in logins:
                await revoke(session, tokens)


def main() -> int:
    try:
        with ssh_tunnel() as sock:
            asyncio.run(run(sock))
    except (SetupError, aiohttp.ClientError) as err:
        log(f"ERROR: {err}")
        print(json.dumps({"changed": changed, "error": str(err)}))
        return 1
    for item in changed:
        log(f"changed: {item}")
    print(json.dumps({"changed": changed}))
    return 0


sys.exit(main())
