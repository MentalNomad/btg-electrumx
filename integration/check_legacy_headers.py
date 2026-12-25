#!/usr/bin/env python3
"""Check the installed BTG wheel against two offline upstream mainnet blocks."""

import argparse
import json
from pathlib import Path

from electrumx.lib.coins import BitcoinGold
from electrumx.lib.hash import hex_str_to_hash
from electrumx.server.session import ElectrumX


def check_block(source, height):
    path = source / 'tests' / 'blocks' / f'bitcoingold_mainnet_{height}.json'
    data = json.loads(path.read_text(encoding='utf-8'))
    assert data['height'] == height
    block = BitcoinGold.block(bytes.fromhex(data['block']), height)
    assert BitcoinGold.header_hash_rev(block.header) == hex_str_to_hash(data['hash'])
    assert BitcoinGold.header_prevhash_rev(block.header) == hex_str_to_hash(data['previousblockhash'])
    assert [tx.txid_rev for tx in block.transactions] == [hex_str_to_hash(txid) for txid in data['tx']]

    header = ElectrumX._legacy_btg_header(block.header, height)
    assert header['block_height'] == height
    assert header['prev_block_hash'] == data['previousblockhash']
    assert header['merkle_root'] == data['merkleroot']
    assert header['nonce'] == data['nonce']
    assert header['timestamp'] == data['time']
    assert header['bits'] == int(data['bits'], 16)
    print(f'BTG mainnet {height} passed with {len(block.transactions)} transactions')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path, help='Patched ElectrumX source checkout')
    args = parser.parse_args()
    if not __debug__:
        parser.error('Run with Python assertions enabled')
    for height in (80000, 499912):
        check_block(args.source, height)
