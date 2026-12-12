#!/usr/bin/env python3
"""Parse delivered BTG profiles with the installed compatibility candidate; no services."""
import json
import re
import subprocess
import sys

from check_config import ROOT, PROFILES, parse, validate

SCRIPT = '''import json, os
import electrumx
from electrumx.server.env import Env
assert electrumx.__version__ == "2.0.1+btglegacy1", electrumx.__version__
env = Env()
assert env.coin.NAME == "BitcoinGold" and env.coin.NET == os.environ["NET"]
assert env.allow_legacy_protocol == (os.environ.get("ALLOW_LEGACY_PROTOCOL") == "1")
assert env.db_engine == "leveldb" and env.peer_discovery == env.PD_SELF
assert not env.peer_announce and not env.report_services
assert all(str(service.host) == "127.0.0.1" for service in env.services)
features = env.coin.SESSIONCLS.server_features(env)
assert features["protocol_min"] == ("1.2" if env.allow_legacy_protocol else "1.4")
print(json.dumps({"network": env.coin.NET, "flag": os.environ.get("ALLOW_LEGACY_PROTOCOL"),
    "legacy": env.allow_legacy_protocol,
    "protocol_min": features["protocol_min"], "private_services": True,
    "peer_discovery_disabled": True, "version": electrumx.__version__}))
'''


def main():
    results = []
    for profile in PROFILES:
        values = parse(ROOT / 'config' / f'{profile}.env.example')
        validate(profile, values)
        values['DAEMON_URL'] = re.sub(r'\$\{BTG_[A-Z_]+\}', 'config-check', values['DAEMON_URL'])
        values.pop('ALLOW_LEGACY_PROTOCOL', None)
        for flag in (None, '', '0', '1'):
            if flag is not None:
                values['ALLOW_LEGACY_PROTOCOL'] = flag
            child = subprocess.run([sys.executable, '-I', '-B', '-c', SCRIPT],
                env=values, check=True,
                capture_output=True, text=True)
            results.append(json.loads(child.stdout))
    print(json.dumps({'status': 'passed', 'installed_profile_checks': results}, indent=2))


if __name__ == '__main__':
    main()
