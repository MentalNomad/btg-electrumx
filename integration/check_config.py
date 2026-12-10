#!/usr/bin/env python3
"""Check sanitized ElectrumX 2.0.0 profile shape and pinned source support."""

from pathlib import Path
import re
import os
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
PROFILES = {
    "mainnet": ("mainnet", 22443, 22445, 22446),
    "testnet": ("testnet", 22453, 22445, 22446),
    "regtest": ("regtest", 22443, 22445, 22446),
}
REQUIRED = {
    "COIN", "NET", "DB_ENGINE", "DB_DIRECTORY", "DAEMON_URL",
    "PEER_DISCOVERY", "PEER_ANNOUNCE", "SERVICES", "REPORT_SERVICES",
}


def parse(path):
    values = {}
    for number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            raise ValueError(f"{path.name}:{number}: expected KEY=value")
        key, value = line.split("=", 1)
        if not re.fullmatch(r"[A-Z][A-Z0-9_]*", key) or key in values:
            raise ValueError(f"{path.name}:{number}: invalid or duplicate key {key!r}")
        values[key] = value.strip().strip('"').strip("'")
    missing = REQUIRED - values.keys()
    if missing:
        raise ValueError(f"{path.name}: missing {', '.join(sorted(missing))}")
    return values


def validate(profile, values):
    net, daemon_port, tcp_port, admin_port = PROFILES[profile]
    expected = {
        "COIN": "BitcoinGold", "NET": net, "DB_ENGINE": "leveldb",
        "PEER_DISCOVERY": "self", "PEER_ANNOUNCE": "",
        "REPORT_SERVICES": "",
    }
    for key, value in expected.items():
        if values[key] != value:
            raise ValueError(f"{profile}: {key} must be {value!r}, got {values[key]!r}")
    if not values["DB_DIRECTORY"].endswith(f"/{profile}-v2"):
        raise ValueError(f"{profile}: DB_DIRECTORY must end in /{profile}-v2")
    daemon = values["DAEMON_URL"]
    if not daemon.startswith('http://${BTG_') or not daemon.endswith(f"@127.0.0.1:{daemon_port}/"):
        raise ValueError(f"{profile}: daemon must use injected BTG credentials and loopback port {daemon_port}")
    if not re.search(r"\$\{BTG_[A-Z_]+_USER\}", daemon) or not re.search(r"\$\{BTG_[A-Z_]+_PASSWORD\}", daemon):
        raise ValueError(f"{profile}: daemon user/password must be injected from environment")
    expected_services = f"tcp://127.0.0.1:{tcp_port},rpc://127.0.0.1:{admin_port}"
    if values["SERVICES"] != expected_services:
        raise ValueError(f"{profile}: SERVICES must be {expected_services!r}")


def check_upstream(path):
    revision = subprocess.run(
        ["git", "-C", str(path), "rev-parse", "HEAD"],
        check=True, capture_output=True, text=True,
    ).stdout.strip()
    expected_revision = "280cb339aa158e099eb936033eecd15719770651"
    if revision != expected_revision:
        raise ValueError(f"upstream checkout must be pinned at {expected_revision}, got {revision}")
    coins = (path / "src/electrumx/lib/coins.py").read_text(encoding="utf-8")
    env = (path / "src/electrumx/server/env.py").read_text(encoding="utf-8")
    peers = (path / "src/electrumx/server/peers.py").read_text(encoding="utf-8")
    checks = {
        "BitcoinGold mainnet": 'NAME = "BitcoinGold"' in coins and 'NET = "mainnet"' in coins,
        "BitcoinGold testnet": "class BitcoinGoldTestnet(BitcoinGold):" in coins and "NET = 'testnet'" in coins,
        "BitcoinGold regtest": "class BitcoinGoldRegtest(BitcoinGold):" in coins and "NET = 'regtest'" in coins,
        "DB_ENGINE": "self.db_engine_enum()" in env,
        "PEER_DISCOVERY=self": "elif pd == 'self':" in env,
        "SERVICES/RPC bindings": "self.services_to_run()" in env,
        "self excludes coin hard-coded peers": "if self.env.peer_discovery != self.env.PD_SELF:" in peers,
        "discovery only runs in on mode": "if self.env.peer_discovery != self.env.PD_ON:" in peers,
    }
    failed = [name for name, ok in checks.items() if not ok]
    if failed:
        raise ValueError(f"upstream source missing expected support: {', '.join(failed)}")
    return len(checks)


def instantiate_env(path, profile, values):
    """Have the pinned upstream parse each profile in a clean, no-daemon process."""
    net, daemon_port, tcp_port, admin_port = PROFILES[profile]
    # Parse the profile values themselves; otherwise a reconstructed ideal profile
    # could pass even though the delivered input is rejected by upstream.
    clean = dict(values)
    clean["DAEMON_URL"] = re.sub(r"\$\{BTG_[A-Z_]+\}", "config-check", clean["DAEMON_URL"])
    script = r'''from electrumx.server.env import Env
env = Env()
assert env.coin.NAME == "BitcoinGold", env.coin.NAME
assert env.coin.NET == EXPECTED_NET, env.coin.NET
assert env.db_engine == "leveldb", env.db_engine
assert env.peer_discovery == env.PD_SELF, env.peer_discovery
assert env.peer_announce is False, env.peer_announce
assert not env.report_services, env.report_services
actual = sorted((service.protocol, str(service.host), service.port) for service in env.services)
expected = sorted([("tcp", "127.0.0.1", EXPECTED_TCP), ("rpc", "127.0.0.1", EXPECTED_ADMIN)])
assert actual == expected, actual
'''.replace("EXPECTED_NET", repr(net)).replace("EXPECTED_TCP", str(tcp_port)).replace("EXPECTED_ADMIN", str(admin_port))
    child_env = {key: os.environ[key] for key in ("PATH", "SYSTEMROOT", "WINDIR") if key in os.environ}
    child_env["PYTHONPATH"] = str(path / "src")
    child_env.update(clean)
    result = subprocess.run(
        [sys.executable, "-c", script], cwd=path, env=child_env,
        capture_output=True, text=True,
    )
    if result.returncode:
        detail = (result.stderr or result.stdout).strip()
        raise ValueError(f"upstream Env rejected {profile} profile: {detail}")


def main():
    upstream = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else None
    try:
        for profile in PROFILES:
            validate(profile, parse(ROOT / "config" / f"{profile}.env.example"))
        supported = check_upstream(upstream) if upstream else None
        if upstream:
            for profile in PROFILES:
                instantiate_env(upstream, profile, parse(ROOT / "config" / f"{profile}.env.example"))
    except (OSError, ValueError) as exc:
        print(f"config check failed: {exc}", file=sys.stderr)
        return 1
    print("3 sanitized profiles pass structural and isolation checks")
    if supported is not None:
        print(f"pinned source has all {supported} checked BTG/config capabilities")
        print("upstream Env instantiated all 3 profiles with expected private services and no reports")
    else:
        print("source capability check skipped (pass pinned upstream checkout path)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
