#!/usr/bin/env python3
"""Finite protocol feasibility experiment, not a released-wallet qualification.

Uses a fresh private BTG node, one server DB, and real old/new wire sessions.
Executes only the two unchanged released-client header codec functions as an oracle.
The accepted operator candidate and all other projects remain untouched.
"""
import argparse
import ast
import asyncio
import hashlib
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import time
import traceback

ROOT = Path(__file__).resolve().parents[1]
STUDY = ROOT / 'dependencies/electrumx-legacy-study'
OLD = ROOT / 'dependencies/electrumg-3.2.1'
sys.path.insert(0, str(STUDY / 'src'))
from qualify import (Node, eventually, ECPrivkey, parse_descriptor, bitcoin,
                     Transaction, PartialTxOutput, signed_spend)
from electrumx.server.session import ElectrumX

PORTS = (25443, 25444, 25445, 25446)


def legacy_codec():
    path = OLD / 'lib/blockchain.py'
    tree = ast.parse(path.read_text())
    names = {'serialize_header', 'deserialize_header'}
    functions = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names]
    assert len(functions) == 2
    helpers = {'int_to_hex': lambda n, length: (n % (1 << (8 * length))).to_bytes(length, 'little').hex(),
               'rev_hex': lambda s: bytes.fromhex(s)[::-1].hex(),
               'hash_encode': lambda b: b[::-1].hex(),
               'hex_to_int': lambda b: int.from_bytes(b, 'little')}
    exec(compile(ast.Module(body=functions, type_ignores=[]), str(path), 'exec'), helpers)
    return helpers, hashlib.sha256(path.read_bytes()).hexdigest()


class Wire:
    def __init__(self, reader, writer, legacy=False):
        self.reader, self.writer, self.legacy = reader, writer, legacy
        self.ident, self.pending, self.notifications = 0, {}, []

    @classmethod
    async def open(cls, legacy=False):
        reader, writer = await asyncio.wait_for(asyncio.open_connection(
            '127.0.0.1', PORTS[2], limit=4_000_000), 8)
        return cls(reader, writer, legacy)

    async def send(self, method, *params):
        self.ident += 1
        value = {'id': self.ident, 'method': method, 'params': list(params)}
        if not self.legacy:
            value['jsonrpc'] = '2.0'
        self.writer.write((json.dumps(value) + '\n').encode())
        await self.writer.drain()
        return self.ident

    async def receive(self, ident, timeout=20):
        async def wait():
            while ident not in self.pending:
                line = await self.reader.readline()
                if not line:
                    raise ConnectionError('server closed connection')
                value = json.loads(line)
                if value.get('id') is None:
                    self.notifications.append(value)
                else:
                    self.pending[value['id']] = value
            return self.pending.pop(ident)
        return await asyncio.wait_for(wait(), timeout)

    async def request(self, method, *params, error=False):
        response = await self.receive(await self.send(method, *params))
        if error:
            assert response.get('error'), response
            return response['error']
        assert not response.get('error'), response
        return response['result']

    async def close(self):
        self.writer.close()
        await self.writer.wait_closed()


class StudyServer:
    def __init__(self, run, node):
        self.run, self.node, self.proc = run, node, None
        self.db = run / 'server-db'
        self.db.mkdir()
        self.starts = 0

    async def start(self, enabled):
        self.starts += 1
        env = os.environ.copy()
        env.update(PYTHONPATH=str(STUDY / 'src'), PYTHONDONTWRITEBYTECODE='1',
            COIN='BitcoinGold', NET='regtest', DB_ENGINE='leveldb', DB_DIRECTORY=str(self.db),
            DAEMON_URL=f'http://{self.node.auth}@127.0.0.1:{self.node.port}/',
            SERVICES=f'tcp://127.0.0.1:{PORTS[2]},rpc://127.0.0.1:{PORTS[3]}',
            REPORT_SERVICES='', PEER_DISCOVERY='self', PEER_ANNOUNCE='',
            ALLOW_ROOT='1', ALLOW_LEGACY_PROTOCOL='1' if enabled else '0', CACHE_MB='64')
        for name in ('SSL_CERTFILE', 'SSL_KEYFILE', 'DROP_CLIENT'):
            env.pop(name, None)
        self.output = (self.run / f'server-{self.starts}.log').open('ab')
        self.proc = subprocess.Popen([sys.executable, '-m', 'electrumx.cli.electrumx_server'],
                                    env=env, stdout=self.output, stderr=subprocess.STDOUT)
        async def ready():
            if self.proc.poll() is not None:
                raise ValueError('study server exited; inspect its private run log')
            connection = await Wire.open()
            try:
                await connection.request('server.version', 'legacy-feasibility-modern', '1.4')
                return (await connection.request('blockchain.headers.subscribe'))['height'] == self.node.rpc('getblockcount')
            finally:
                await connection.close()
        await eventually(ready, 'study server indexing', timeout=180)

    async def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.send_signal(signal.SIGTERM)
            await asyncio.to_thread(self.proc.wait, 60)
        if hasattr(self, 'output'):
            self.output.close()


async def disabled_checks():
    old = await Wire.open(legacy=True)
    try:
        rejected = await old.request('server.version', '3.2.1', '1.2', error=True)
    finally:
        await old.close()
    early = await Wire.open(legacy=True)
    try:
        first_rejected = await early.request('blockchain.headers.subscribe', error=True)
    finally:
        await early.close()
    modern = await Wire.open()
    try:
        version = await modern.request('server.version', 'modern-1.4', '1.4')
        features = await modern.request('server.features')
        tip = await modern.request('blockchain.headers.subscribe')
        await modern.request('blockchain.block.get_header', 0, error=True)
        assert features['protocol_min'] == '1.4'
        assert set(tip) == {'hex', 'height'}
        return {'legacy_negotiation_error': rejected, 'legacy_first_message_error': first_rejected,
                'modern_version': version, 'protocol_min': features['protocol_min'], 'height': tip['height']}
    finally:
        await modern.close()


async def experiment(run, record):
    codec, codec_hash = legacy_codec()
    record['legacy_codec_source_sha256'] = codec_hash
    record['historical_codec'] = []
    manifest = json.loads((ROOT / 'fixtures/history/manifest.json').read_text())
    for fixture in manifest['headers']:
        raw = bytes.fromhex((ROOT / 'fixtures/history' / fixture['file']).read_text())
        assert hashlib.sha256(raw).hexdigest() == fixture['sha256']
        height = fixture['height']
        decoded = ElectrumX._legacy_btg_header(raw, height)
        assert decoded == codec['deserialize_header'](raw, height)
        encoded = bytes.fromhex(codec['serialize_header'](decoded, legacy=height < fixture['fork_height']))
        blockhash = hashlib.sha256(hashlib.sha256(encoded).digest()).digest()[::-1].hex()
        assert blockhash == fixture['block_hash']
        record['historical_codec'].append({'network': fixture['network'], 'height': height,
            'bytes': len(raw), 'hash': blockhash, 'legacy_codec_agrees': True})
    node = Node(run, 'node', PORTS[0], PORTS[1])
    server = StudyServer(run, node)
    old = modern = None
    extras = []
    try:
        await node.start()
        key = bytes.fromhex('11' * 32)
        pub = ECPrivkey(key).get_public_key_bytes(compressed=True)
        mining = parse_descriptor(f'pkh({pub.hex()})')
        address = mining.expand().address()
        await asyncio.to_thread(node.rpc, 'generatetoaddress', 2002, address)
        record['node'] = {'subversion': node.rpc('getnetworkinfo')['subversion'],
                          'height': node.rpc('getblockcount'), 'connections': node.rpc('getconnectioncount')}
        await server.start(False)
        record['off_before'] = await disabled_checks()
        await server.stop()
        await server.start(True)
        old, modern = await Wire.open(True), await Wire.open()
        # Exact old ordering and JSON shape, including queued requests without jsonrpc marker.
        header_id = await old.send('blockchain.headers.subscribe')
        version_id = await old.send('server.version', '3.2.1', '1.2')
        duplicate_id = await old.send('server.version', '3.2.1', '1.2')
        initial_header = (await old.receive(header_id))['result']
        old_version = (await old.receive(version_id))['result']
        repeat = await old.receive(duplicate_id)
        assert repeat.get('result') == old_version and old_version[1] == '1.2', repeat
        modern_version = await modern.request('server.version', 'modern-1.4', '1.4')
        assert modern_version[1] == '1.4'
        assert (await modern.request('blockchain.headers.subscribe'))['height'] == 2002
        assert (await old.request('server.features'))['protocol_min'] == '1.2'
        assert initial_header['block_height'] == 2002
        record['coexistence'] = {'old_version': old_version, 'modern_version': modern_version,
            'same_listener': PORTS[2], 'same_database': str(server.db), 'pre_version_header': True,
            'queued_identical_version_ping': True, 'legacy_header_fields': sorted(initial_header)}
        # Pre-negotiation is one-shot and expires, rather than enabling anonymous RPCs.
        single = await Wire.open(True)
        extras.append(single)
        await single.request('blockchain.headers.subscribe')
        await single.request('blockchain.headers.subscribe', error=True)
        await single.close()
        extras.remove(single)
        idle = await Wire.open(True)
        extras.append(idle)
        await idle.request('blockchain.headers.subscribe')
        grace_start = time.monotonic()
        await asyncio.wait_for(idle.reader.read(), 13)
        record['pre_version_grace_closed_seconds'] = round(time.monotonic() - grace_start, 3)
        await idle.close()
        extras.remove(idle)
        for name, version in [('x' * 101, '1.2'), ('bounded-test', '1.' + '2' * 1000),
                              ('bounded-test', [{'nested': 'x' * 1000}, '1.2']),
                              ('bounded-test', [['1.2'], '1.2'])]:
            oversized = await Wire.open(True)
            extras.append(oversized)
            await oversized.request('server.version', name, version, error=True)
            await oversized.close()
            extras.remove(oversized)
        record['oversized_handshake_inputs_rejected'] = True
        raw12 = await Wire.open(True)
        decoded13 = await Wire.open()
        extras.extend((raw12, decoded13))
        await raw12.request('server.version', 'raw-mode-test', '1.2')
        assert set(await raw12.request('blockchain.headers.subscribe', True)) == {'hex', 'height'}
        await decoded13.request('server.version', 'decoded-mode-test', '1.3')
        assert set(await decoded13.request('blockchain.headers.subscribe')) == {'hex', 'height'}
        assert (await decoded13.request('blockchain.headers.subscribe', False))['block_height'] == 2002
        assert await decoded13.request('blockchain.block.header', 2002) == await modern.request('blockchain.block.header', 2002)
        await decoded13.request('blockchain.block.header', 2002, 0, error=True)
        record['headers'] = []
        for height in (0, 1, 1999, 2000, 2001, 2002):
            legacy = await old.request('blockchain.block.get_header', height)
            raw = bytes.fromhex(await modern.request('blockchain.block.header', height))
            expected = codec['deserialize_header'](raw, height)
            assert legacy == expected, (height, legacy, expected)
            encoded = bytes.fromhex(codec['serialize_header'](legacy, legacy=height < 2000))
            blockhash = hashlib.sha256(hashlib.sha256(encoded).digest()).digest()[::-1].hex()
            assert blockhash == node.rpc('getblockhash', height), (height, blockhash)
            record['headers'].append({'height': height, 'bytes': len(raw), 'hash': blockhash,
                                      'unchanged_legacy_codec_matches': True})
        record['chunks'] = []
        for index in (0, 7):
            chunk = await old.request('blockchain.block.get_chunk', index)
            modern_chunk = await modern.request('blockchain.block.headers', index * 252, 252)
            assert isinstance(chunk, str) and chunk == modern_chunk['hex']
            record['chunks'].append({'index': index, 'start': index * 252, 'count': modern_chunk['count'],
                                     'bytes': len(chunk) // 2, 'sha256': hashlib.sha256(bytes.fromhex(chunk)).hexdigest()})
        record['input_rejections'] = []
        for arg in (-1, True, 'zero', 1.5):
            for method in ('blockchain.block.get_header', 'blockchain.block.get_chunk'):
                error = await old.request(method, arg, error=True)
                record['input_rejections'].append({'method': method, 'argument': arg, 'error': error})
        await old.request('blockchain.block.get_header', 10**20, error=True)
        assert await old.request('blockchain.block.get_chunk', 10**20) == ''
        record['beyond_tip_chunk_empty'] = True
        await old.request('server.version', '3.2.1', '1.4', error=True)
        await old.request('server.version', 'changed-identity', '1.2', error=True)
        assert (await old.request('server.version', '3.2.1', '1.2'))[1] == '1.2'
        await modern.request('server.version', 'modern-1.4', '1.4', error=True)
        await modern.request('blockchain.block.get_header', 0, error=True)
        receive = parse_descriptor(f'pkh({ECPrivkey(bytes.fromhex("22" * 32)).get_public_key_bytes(compressed=True).hex()})').expand().address()
        sh = bitcoin.address_to_scripthash(receive)
        assert await old.request('blockchain.scripthash.subscribe', sh) is None
        assert await modern.request('blockchain.scripthash.subscribe', sh) is None
        coinbase_block = node.rpc('getblockhash', 1)
        coinbase = node.rpc('getblock', coinbase_block, 2)['tx'][0]
        previous = Transaction(node.rpc('getrawtransaction', coinbase['txid'], False, coinbase_block))
        tx = signed_spend(previous, mining, [PartialTxOutput.from_address_and_value(receive, 1_000_000),
            PartialTxOutput.from_address_and_value(address, previous.outputs()[0].value - 1_010_000)], {pub: key})
        raw_tx, txid = tx.serialize_to_network(), tx.txid()
        assert node.rpc('testmempoolaccept', [raw_tx])[0]['allowed']
        assert await old.request('blockchain.transaction.broadcast', raw_tx) == txid
        await asyncio.to_thread(node.rpc, 'generatetoaddress', 1, address)
        async def confirmed():
            return await old.request('blockchain.scripthash.get_history', sh) == [{'tx_hash': txid, 'height': 2003}]
        await eventually(confirmed, 'legacy confirmation')
        for method, params in [('blockchain.scripthash.get_history', (sh,)),
                               ('blockchain.scripthash.get_balance', (sh,)),
                               ('blockchain.scripthash.listunspent', (sh,)),
                               ('blockchain.transaction.get_merkle', (txid, 2003)),
                               ('blockchain.transaction.get', (txid,))]:
            assert await old.request(method, *params) == await modern.request(method, *params)
        proof = await old.request('blockchain.transaction.get_merkle', txid, 2003)
        value, pos = bytes.fromhex(txid)[::-1], proof['pos']
        for item in proof['merkle']:
            sibling = bytes.fromhex(item)[::-1]
            value = hashlib.sha256(hashlib.sha256(sibling + value if pos & 1 else value + sibling).digest()).digest()
            pos >>= 1
        header = await old.request('blockchain.block.get_header', 2003)
        assert value[::-1].hex() == header['merkle_root']
        assert await old.request('blockchain.transaction.get', txid) == raw_tx
        assert (await old.request('blockchain.scripthash.get_balance', sh))['confirmed'] == 1_000_000
        status = hashlib.sha256(f'{txid}:2003:'.encode()).hexdigest()
        assert any(n['method'] == 'blockchain.scripthash.subscribe' and n['params'] == [sh, status] for n in old.notifications)
        assert any(n['method'] == 'blockchain.scripthash.subscribe' and n['params'] == [sh, status] for n in modern.notifications)
        assert any(n['method'] == 'blockchain.headers.subscribe' and n['params'][0].get('block_height') == 2003 for n in old.notifications)
        assert any(n['method'] == 'blockchain.headers.subscribe' and n['params'][0].get('height') == 2003 for n in modern.notifications)
        async def alternate_notifications():
            await raw12.request('server.ping')
            await decoded13.request('server.ping')
            return (any(n['method'] == 'blockchain.headers.subscribe' and n['params'][0].get('height') == 2003 for n in raw12.notifications)
                    and any(n['method'] == 'blockchain.headers.subscribe' and n['params'][0].get('block_height') == 2003 for n in decoded13.notifications))
        await eventually(alternate_notifications, 'explicit raw/decoded notifications', timeout=15)
        record['legacy_optional_raw_modes_and_notifications'] = True
        record['transaction'] = {'txid': txid, 'confirmed_height': 2003, 'balance': 1_000_000,
            'legacy_broadcast_accepted_by_node': True, 'old_new_queries_equal': True,
            'merkle_root_matches_header': True, 'both_header_notification_shapes': True}
        (ROOT / 'logs' / f'{run.name}.json').write_text(json.dumps(record, indent=2) + '\n')
        print('off/on, same-server old/new requests, header codecs and confirmed transaction passed', flush=True)
        started = time.monotonic()
        await asyncio.sleep(61)
        assert (await old.request('server.version', '3.2.1', '1.2'))[1] == '1.2'
        record['keepalive_after_seconds'] = round(time.monotonic() - started, 3)
        for connection in extras:
            await connection.close()
        extras.clear()
        await old.close(); old = None
        await modern.close(); modern = None
        await server.stop()
        await server.start(False)
        record['off_after'] = await disabled_checks()
        assert record['off_after']['height'] == 2003
        record['same_database_reopened_after_disable'] = True
    finally:
        for connection in (old, modern, *extras):
            if connection:
                try:
                    await connection.close()
                except OSError:
                    pass
        try:
            await server.stop()
        finally:
            try:
                await node.stop()
            finally:
                # Own Popen objects only; still clean up if startup/RPC shutdown failed.
                for service in (server, node):
                    if service.proc and service.proc.poll() is None:
                        service.proc.send_signal(signal.SIGKILL)
                        await asyncio.to_thread(service.proc.wait, 20)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-name', required=True)
    args = parser.parse_args()
    if not args.run_name or any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_' for c in args.run_name):
        parser.error('use a simple fresh run name')
    os.umask(0o077)
    for port in PORTS:
        with socket.socket() as probe:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            probe.bind(('127.0.0.1', port))
    run = ROOT / 'runtime' / args.run_name
    run.mkdir(exist_ok=False)
    record = {'status': 'running', 'run': str(run),
              'upstream': '39d477f31727ff95ce99694f6d8cb4a4cd7bd633',
              'released_client': '9ccaacedfe8f0fe378348a16ff19292bd3c05808',
              'scope': 'real protocol experiment; unchanged old header codec only, not full old wallet/GUI',
              'started_utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}
    try:
        asyncio.run(experiment(run, record))
        record['status'] = 'passed'
    except BaseException:
        record['status'] = 'failed'
        record['error'] = traceback.format_exc()
        raise
    finally:
        record['ended_utc'] = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
        (ROOT / 'logs' / f'{args.run_name}.json').write_text(json.dumps(record, indent=2) + '\n')
        print(record['status'], flush=True)


if __name__ == '__main__':
    main()
