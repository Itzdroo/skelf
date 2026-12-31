# Solana adapter: the plan

Branch `solana-adapter`. Nothing merges to main until one real case runs end to
end and produces a report the graph and rules can consume.

## What the pipeline expects of a chain

`FlowAnalyzer.client_for` picks a client by `ChainConfig.family`. Two families
exist today, `evm` and `tron`, and both clients expose the same surface, which is
what lets ingestion and everything after it stay written once:

- `normalize_address(address)` and the class-level `address_codec`
- `resolve_block_range(from_block, to_block)`
- `get_transfer_logs_for_participant(address, from_block, to_block)`
- `get_transfer_logs_for_contract(address, from_block, to_block)`
- `get_transfer_logs_for_transaction(tx_hash)`
- `get_block_timestamp(block_number)`
- `get_token_metadata(contract_address)`
- `is_contract(address)`, `take_warnings()`, `max_block_range`, `max_trace_addresses`

A Solana client implements the same names. The unit it is handed as "block" is a
slot, and a "transaction hash" is a base58 signature.

## Reading transfers

`eth_getLogs` has no Solana equivalent, so a participant read is:

1. `getSignaturesForAddress` for the address, paged back over the window.
2. `getTransaction(signature, {maxSupportedTransactionVersion: 0, encoding: "jsonParsed"})`
   for each one.
3. Take the SPL and native SOL movement from the **balance deltas**: the
   `preTokenBalances` / `postTokenBalances` pairs give (owner, mint, amount) per
   account, and `preBalances` / `postBalances` give lamport deltas per account
   index. A transfer is a mint whose owner lost and another owner gained in the
   same transaction, plus the fee payer's lamport delta for SOL.
4. Instructions are not the source: a routed swap moves value through three
   programs, and the deltas are what actually left the wallet.

That means a Solana "log row" is synthesised, and it has to carry the fields
`normalize_log` gives the EVM path: address (the mint, or the native sentinel),
topics in EVM shape are not meaningful, so the row carries the transfer fields
directly and the decoder path for Solana reads them from there.

## Model changes this needs

`DecodedTransferEvent.event_type` and `asset_standard` are closed Literals
(`erc20_transfer`, `erc721_transfer`, `trc20_transfer`, `native_transfer`;
`ERC20`, `ERC721`, `TRC20`, `NATIVE`). Solana adds `spl_transfer` and `SPL`, and
every place that switches on those values has to be found before the first
commit: the graph labels, the report copy, the rules, the caveat, the export.

`ChainConfig` gains `solana` with `family="solana"`, base58 `address_hint`,
`block_seconds=0.4`, and `rpc_env_var="SOLANA_RPC_URL"` with
`fallback_rpc_env_var=None`.

## Credentials

The Helius key is in Render's environment as `HELIUS_API_KEY` for the deployed
service, and answers from the sandbox as
`https://mainnet.helius-rpc.com/?api-key=...`. It is not in the repo and must
never be.

## Corpus

Every case we trace with a known outcome becomes a labelled incident, and a
Solana case counts as a Solana incident. The gate does not move: 30 incidents,
300 labelled wallets and 60 misses before anything is trained on it. The corpus
lives on the `value-following` branch (`corpus/cases.json`), so a Solana incident
is added there, with its source URL, and scored with `scripts/score_corpus.py`.
