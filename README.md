# Bitcoin Gold ElectrumX operator source

This source-only snapshot records the Bitcoin Gold ElectrumX 2.0.1 operator configuration and the optional BTG legacy-client compatibility patch. It is not an ElectrumX release or a live backup of an index.

## Use

Start from the official ElectrumX 2.0.1 source: https://github.com/spesmilo/electrumx. Use the upstream license and install instructions and the pinned dependency files here. Treat the two legacy patch variants separately; patches/electrumx-2.0.1-btg-legacy.patch is the later candidate. Verify the exact upstream tag before applying any patch and keep legacy protocol opt-in. Prefer regtest for bring-up; keep local configs, Core RPC credentials, TLS private keys and indexed chain data outside the checkout. Review config/*.example and run the matching integration/check_config.py or integration/check_legacy_config.py from this directory. The standard checker expects the pinned local upstream checkout at source/; the legacy checker expects the patched package in the current Python environment. The example RPC credentials are environment variable references, not saved secrets.

Source baseline: operator checkout c6dfc07. This handoff intentionally excludes runtime, production settings, historical endpoint data, qualification logs and binaries. ElectrumX derivative code retains the original [MIT license and copyright notices](LICENSE); the bundled trust file retains config/trust/CERTIFI-LICENSE. Nothing here is a production cutover.

## December 12 source refresh

Preserves the packing and check script improvements from 8d20b65. To reproduce the original tool invocation, reconstruct the pinned upstream bundle and checksum input manifests described by the script; local bundles, logs and runtime artifacts are not included here. Legacy protocol remains opt-in, and the code backup does not verify a running digest or cutover.
