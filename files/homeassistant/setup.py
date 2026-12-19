"""Set up and manage Home Assistant through its own APIs.

Run by playbooks/homeassistant_config.yaml inside the Home Assistant container
(it has Python and aiohttp; the OS doesn't), talking to Home Assistant on
127.0.0.1. Parameters arrive as one JSON line on stdin ahead of this script,
so secrets never appear on a command line. The last line printed is a JSON
summary: {"changed": [...]}. Nothing secret is printed.

Trusting the proxy needs a restart, and under Home Assistant OS a restart
replaces the container this runs in. So the setup stages the new HTTP settings
and exits with status 3 ("restarting"); the playbook runs it again, and that
run confirms (promotes) the settings once Home Assistant is back.

Actions:
  setup   Onboard the owner if Home Assistant isn't onboarded yet (otherwise
          log in as the owner), finish any remaining onboarding steps, apply
          the general settings and analytics choices, and trust the reverse
          proxy. Each part only changes what differs, so a rerun is a no-op.
  reload  Log in and reload all YAML configuration (homeassistant.reload_all).

Logins are revoked before exiting, so runs don't pile up refresh tokens.
"""

import asyncio
import ipaddress
import json
import sys
import time

import aiohttp

# PARAMS is injected by the loader (see the playbook).
P = PARAMS  # noqa: F821
URL = P["url"].rstrip("/")
CLIENT_ID = URL + "/"
REDIRECT_URI = URL + "/?auth_callback=1"
# Metadata fields in http/config's configs, not settings
HTTP_META = ("created_at", "error", "error_message")

changed: list[str] = []


def log(msg: str) -> None:
    print(msg, flush=True)


class SetupError(Exception):
    pass


class Restarting(Exception):
    """Home Assistant is restarting to try new settings: run the setup again."""


RESTARTING = 3


async def wait_until_up(session: aiohttp.ClientSession, timeout: int = 600) -> None:
    """Wait until the frontend is served, which means onboarding is set up too.

    The frontend depends on onboarding, so once /manifest.json answers,
    /api/onboarding answers if (and only if) onboarding isn't finished.
    """
    deadline = time.monotonic() + timeout
    while True:
        try:
            async with session.get(f"{URL}/manifest.json") as resp:
                if resp.status == 200:
                    return
        except aiohttp.ClientError:
            pass
        if time.monotonic() > deadline:
            raise SetupError(f"Home Assistant didn't answer at {URL} within {timeout}s")
        await asyncio.sleep(5)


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
    return await token_from_code(session, code)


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
    return await token_from_code(session, result["result"])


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


async def wait_until_running(ws: WS, timeout: int = 600) -> None:
    """Wait until Home Assistant has finished starting.

    The frontend answers before every integration is loaded; until then some
    commands (analytics, for one) are still unknown.
    """
    deadline = time.monotonic() + timeout
    while (await ws.call("get_config"))["state"] != "RUNNING":
        if time.monotonic() > deadline:
            raise SetupError(f"Home Assistant didn't finish starting within {timeout}s")
        await asyncio.sleep(5)


async def apply_http(ws: WS) -> None:
    """Trust the reverse proxy: configure on trial (restarts), then promote on the next run."""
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
        return
    pending = state.get("pending")
    if matches(pending) and pending.get("error"):
        # Tried already and Home Assistant fell back to the stable settings
        raise SetupError(f"the new HTTP settings failed to start: {pending.get('error_message')}")
    if state["active_config_type"] != "pending" or not matches(pending):
        conf = {k: v for k, v in state["stable"].items() if k not in HTTP_META} | want
        result = await ws.call("http/config/configure", config=conf)
        if not result.get("restart"):
            raise SetupError("Home Assistant didn't restart for the new HTTP settings")
        raise Restarting("HTTP settings staged; Home Assistant is restarting to try them")
    await ws.call("http/config/promote")
    if not matches((await ws.call("http/config"))["stable"]):
        raise SetupError("promoting the HTTP settings didn't take effect")
    changed.append("HTTP: trusted proxies " + ", ".join(want["trusted_proxies"]))


async def main() -> int:
    tokens = None
    async with aiohttp.ClientSession() as session:
        try:
            await wait_until_up(session)
            steps = await onboarding_steps(session)
            user_done = not any(s["step"] == "user" and not s["done"] for s in steps)
            if P["action"] == "setup":
                if user_done:
                    tokens = await log_in(session)
                else:
                    tokens = await onboard_owner(session)
                    steps = await onboarding_steps(session)
                await finish_onboarding(session, tokens, steps)
                async with WS(session, tokens["access_token"]) as ws:
                    await wait_until_running(ws)
                    await apply_core_config(ws)
                    await apply_analytics(ws)
                    # Last, since it may restart Home Assistant
                    await apply_http(ws)
            elif P["action"] == "reload":
                if not user_done:
                    raise SetupError("Home Assistant isn't onboarded yet; run the setup first")
                tokens = await log_in(session)
                async with WS(session, tokens["access_token"]) as ws:
                    await wait_until_running(ws)
                async with session.post(
                    f"{URL}/api/services/homeassistant/reload_all", json={}, headers=bearer(tokens)
                ) as resp:
                    if resp.status != 200:
                        raise SetupError(f"reload failed: HTTP {resp.status}")
                changed.append("reloaded YAML configuration")
            else:
                raise SetupError(f"unknown action {P['action']}")
        except Restarting as err:
            log(str(err))
            print(json.dumps({"changed": changed, "restarting": True}), flush=True)
            return RESTARTING
        except SetupError as err:
            log(f"ERROR: {err}")
            print(json.dumps({"changed": changed, "error": str(err)}))
            return 1
        finally:
            await revoke(session, tokens)
    for item in changed:
        log(f"changed: {item}")
    print(json.dumps({"changed": changed}))
    return 0


sys.exit(asyncio.run(main()))
