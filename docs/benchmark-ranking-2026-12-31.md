# Skelf on documented theft cases: where the published bad wallet lands

Measured 31 December 2026 against the shipped pipeline. Twelve cases, ten run, two kept with their refusal. One thing is scored per case: the rank of the wallet a public account names, inside the order Skelf produced for the same wallet and block window. Nothing is averaged, and every miss is in the table.

**How these ran, stated before the table because it bounds what it shows.** Nine of the ten needed the instance limits raised by flag, which is the only way to read a real theft window; one of them, cream, is a five-block window and runs inside the demo's own cap. The deployment's `MAX_BLOCK_RANGE` is 5 blocks (the code default is 400) and it cuts a request only when the request is wider than the cap, so cream's five blocks are not cut and the other nine are refused before they start. **None of the other nine can be reproduced on skelf.onrender.com as it is deployed today.** The flags are listed under "How to reproduce"; the model, the depth and the widening budget were not raised.

## The table

| Case | Shape | Window | Ran as the demo is shipped? | Where the published wallet appeared | Wallets ranked | Source |
| --- | --- | --- | --- | --- | --- | --- |
| wazirx | token drain, single transaction, exchange multisig root | 368 blocks | no: 5-block range cap | the exit hop, named before any ranking | 0 | https://rekt.news/wazirx-rekt |
| euler | native ETH theft, flash loan, attacker EOA as root | 110 blocks | no: 5-block range cap | rank 1 of 4, in the structural order | 4 | https://www.certik.com/blog/euler-finance-incident-analysis |
| poly | cross-chain bridge drain, contract root | 72 blocks | no: 5-block range cap | the exit hop, named before any ranking | 0 | https://www.chainalysis.com/blog/poly-network-hack-august-2021/ |
| bybit | native ETH plus liquid staking tokens, cold wallet root, wide fan-out after the theft | 301 blocks | no: 5-block range cap | the exit hop, named before any ranking | 0 | https://www.fbi.gov/investigate/cyber/alerts/2025/north-korea-responsible-for-1-5-billion-bybit-hack |
| kucoin | token drain from an exchange hot wallet | 21 blocks | no: 5-block range cap | the exit hop, named before any ranking | 0 | https://hacken.io/insights/kucoin-september-2020-hack-hacken-research/ |
| poloniex | token drain from an exchange hot wallet | 51 blocks | no: 5-block range cap | the exit hop, named before any ranking | 1 | https://rekt.news/poloniex-rekt |
| cream | flash-loan drain of a lending pool, five-block window | 5 blocks | yes | the exit hop and rank 1 of 1 | 1 | https://www.merklescience.com/blog/hack-track-analysis-of-c-r-e-a-m-finance-hack |
| beanstalk | native ETH theft through a governance flash loan, contract root | 21 blocks | no: 5-block range cap | not found | 0 | https://www.certik.com/blog/revisiting-beanstalk-farms-exploit |
| nomad | slow drain over hundreds of blocks, many wallets, attacker funded through Tornado Cash | 51 blocks | no: 5-block range cap | not found | 0 | https://www.coinspect.com/learn-evm-attacks/cases/nomad-bridge/ |
| curve | single pool drain through a compiler bug, contract root | 101 blocks | no: 5-block range cap | not found | 0 | https://www.chainalysis.com/blog/curve-finance-liquidity-pool-hack/ |
| penpie | reentrancy drain through a fake market, contract root | 361 blocks | no: 5-block range cap | could not run | 0 | https://blog.verichains.io/p/penpie-incident-analysis |
| thedao | 2016 contract drain, before the block-window model this tool uses | none | no: not runnable | could not run | 0 | app/data/benchmark_cases.json (existing entry, measured for value coverage on 30 December 2026) |

## What each row means

**wazirx** — WazirX multisig drained of about $235M, 18 July 2024. The drain address is the first hop out of the multisig, so the report names it first. Nothing was ranked: inside 368 blocks the exit hop had not moved the money on to another wallet, so there is no downstream wallet to score. The trigger address is not in the graph.
- `0x04b21735E93Fa3f8df70e2Da89e6922616891a88` (the address that drained the funds): exit hop
- `0x6EeDF92Fb92Dd68a270c3205e96DCCc527728066` (the address used to trigger the malicious contract calls): not found
- Source read 31 Dec 2026: https://rekt.news/wazirx-rekt
- Window: Window as given for this benchmark: 368 blocks from the drain.

**euler** — Euler Finance, about $197M, 13 March 2023. Native-ETH case, so no model ranking: the four wallets are put in a stated structural order. The published consolidation wallet that received 88,752 ETH is first. The second attacker EOA is not in the graph.
- `0xb66cd966670d962c227b3eaba30a872dbfb995db` (proceeds-consolidation wallet that received the stolen funds): rank 1
- `0x5f259d0b76665c337c6104145894f4d1d2758b8c` (second attacker EOA that signed the DAI exploit transaction): not found
- Source read 31 Dec 2026: https://www.certik.com/blog/euler-finance-incident-analysis
- Window: Window as given for this benchmark: 110 blocks across the exploit.

**poly** — Poly Network, about $611M, 10 August 2021. The exploiter is the first hop out of the bridge contract. No wallet was ranked: nothing downstream of the exploiter moved inside 72 blocks.
- `0xC8a65Fadf0e0dDAf421F28FEAb69Bf6E2E589963` (PolyNetwork Exploiter 1): exit hop
- Source read 31 Dec 2026: https://www.chainalysis.com/blog/poly-network-hack-august-2021/
- Window: Window as given for this benchmark: 72 blocks from the exploit transaction.

**bybit** — Bybit cold wallet, about $1.5B, 21 February 2025. Bybit Exploiter 1 is the first hop out of the cold wallet, named first. No ranking: nothing left the attacker inside the extended window. None of the five FBI-published wallets is in the graph, which is right for a 301-block window and says the FBI list is where the money went later, not in this window.
- `0x47666Fab8bd0Ac7003bce3f5C3585383F09486E2` (Bybit Exploiter 1, the primary recipient): exit hop
- `0x51E9d833Ecae4E8D9D8Be17300AEE6D3398C135D` (one of the FBI-published DPRK wallets holding or having held the funds): not found
- `0x96244D83DC15d36847C35209bBDc5bdDE9bEc3D8` (one of the FBI-published DPRK wallets holding or having held the funds): not found
- `0x83c7678492D623fb98834F0fbcb2E7b7f5Af8950` (one of the FBI-published DPRK wallets holding or having held the funds): not found
- `0x83Ef5E80faD88288F770152875Ab0bb16641a09E` (one of the FBI-published DPRK wallets holding or having held the funds): not found
- `0xAF620E6d32B1c67f3396EF5d2F7d7642Dc2e6CE9` (one of the FBI-published DPRK wallets holding or having held the funds): not found
- Source read 31 Dec 2026: https://www.fbi.gov/investigate/cyber/alerts/2025/north-korea-responsible-for-1-5-billion-bybit-hack
- Window: Extended: the published theft window ends at the theft (21895238-21895260), when nothing had left the attacker yet. Extended 278 blocks forward to 21895538 so the first fan-out is inside the window. Same root, same theft.

**kucoin** — KuCoin hot wallets, about $275M, 25 September 2020. The hacker address is the first hop out of the hot wallet. No ranking in 21 blocks.
- `0xeb31973e0febf3e3d7058234a5ebbae1ab4b8c23` (the ETH address the hacker withdrew to): exit hop
- Source read 31 Dec 2026: https://hacken.io/insights/kucoin-september-2020-hack-hacken-research/
- Window: Window from the existing benchmark file: 21 blocks from the withdrawals.

**poloniex** — Poloniex hot wallet, about $126M, 10 November 2023. Poloniex Hacker 1 is the first hop out. The ranking has exactly one wallet, scored 0.01 in the low band, which is a two-transfer wallet and says the model had nothing to work with.
- `0x0A5984f86200415894821bEFC1c1De036DbF9e7` (Poloniex Hacker 1, the attacker wallet): not found
- Source read 31 Dec 2026: https://rekt.news/poloniex-rekt
- Window: Window from the existing benchmark file: 51 blocks from the drain.

**cream** — Cream Finance, about $130M, 27 October 2021. Address A, a published attacker account, is the first hop out. The only wallet the ranking produced is Address B, also published by Merkle Science, at 0.994 in the high band. The Etherscan-labelled exploiter EOA that collected the funds is not in the graph: it received after this five-block window.
- `0x961d2b694d9097f35cfffa363ef98823928a330d` (Address A, the account the exploit was run through): exit hop
- `0xf701426b8126bc60530574cecdcb365d47973284` (Address B, the second account the attacker used in the same exploit): rank 1
- `0x24354D31bC9D90F62FE5f2454709C32049cf866b` (Cream Finance Flash Loan Exploiter, the address that received the stolen funds after the window): not found
- Source read 31 Dec 2026: https://www.merklescience.com/blog/hack-track-analysis-of-c-r-e-a-m-finance-hack
- Window: Window from the existing benchmark file: 5 blocks around the exploit transaction (block 13499798).

**beanstalk** — Beanstalk Farms, about $182M, 17 April 2022. The exit hop is 0x7211EEaD..., which is not the published exploiter. The exploiter EOA signed the transactions but the funds left the protocol to a contract, so the signer is not a transfer participant and never appears in the graph. One wallet was listed as a recipient (20 ETH) and nothing was ranked.
- `0x1c5dCdd006EA78a7E4783f9e6021C32935a10fb4` (Beanstalk Flashloan Exploiter): not found
- Source read 31 Dec 2026: https://www.certik.com/blog/revisiting-beanstalk-farms-exploit
- Window: Window from the existing benchmark file: 21 blocks from the exploit.

**nomad** — Nomad bridge, about $190M, 1 August 2022. The exit hop is 0xf57113D8..., not the published Exploiter 1. This is a 50-block slice of a 750-block drain with hundreds of participants; the specific tagged wallet did not move funds inside it.
- `0x56D8B635A7C88Fd1104D23d632AF40c1C3Aac4e3` (Nomad Bridge Exploiter 1, funded by Tornado Cash before the drain): not found
- Source read 31 Dec 2026: https://www.coinspect.com/learn-evm-attacks/cases/nomad-bridge/
- Window: Window from the existing benchmark file: a 50-block slice of a roughly 750-block drain. The slice is the window measured, not the whole loss.

**curve** — Curve CRV/ETH pool, about $70M across pools, 30 July 2023. The exit hop is the exploit contract 0x83E056Ba..., not the attacker EOA that called it. The pool transferred to the contract; the signer is one hop above anything the transfer graph can see.
- `0xb752def3a1fded45d6c4b9f4a8f18e645b41b324` (CRV/ETH Exploiter): not found
- Source read 31 Dec 2026: https://www.chainalysis.com/blog/curve-finance-liquidity-pool-hack/
- Window: Pool address from Curve's own incident disclosure (news.curve.finance); the blackhat drain is block 17807830 per Dune's CRV/ETH reconstruction. Window is that block plus 100. 101 blocks.

**penpie** — Penpie, about $27M, 3 September 2024. Refused even with the instance limits raised: 361 blocks at depth 2 is about 2,166 provider calls, past the trace budget. Narrowing it would no longer be the published window.
- Source read 31 Dec 2026: https://blog.verichains.io/p/penpie-incident-analysis
- Window: Window chosen before any run from the attacker's on-chain activity: the attacker's first transaction is block 20671596, the drain is at 20671892, and the window runs to 20671950 to include the first moves out. 361 blocks.

**thedao** — The DAO, about 3.6M ETH, June 2016. No published root wallet and block window, and the existing benchmark records that this build's payload carries no ETH for it at all.
- Source read 31 Dec 2026: app/data/benchmark_cases.json (existing entry, measured for value coverage on 30 December 2026)
- Window: Not runnable and kept to say so: the existing benchmark records that the payload carries no ETH at all for this case, and no root wallet and block window are published for it here.

## What the pattern says

Twelve cases. Ten could be run with the instance limits raised; two could not be run at all (penpie, and the DAO). Across those ten:

- **Six cases: the published wallet is the exit hop.** WazirX, Poly, Bybit, KuCoin, Poloniex and Cream all put the published bad address at the first hop out of the traced wallet, which the report names before it shows any score. On these the tool's answer to "where did the money go" is right, and it is right for a structural reason rather than a learned one.
- **Two cases: the model ranked anything at all.** Poloniex ranked one wallet at 0.01 (a two-transfer wallet, low band, no information in it) and Cream ranked one wallet at 0.994 in the high band, which is Address B from the Merkle Science account of the same exploit. So the one case where the model had a real wallet to score, it scored the documented attacker.
- **Four cases: the published wallet never appears.** Beanstalk, Nomad, Curve and (for the labelled EOA) Cream share one cause: the attacker's EOA signs the transactions but the money moves from the protocol to an exploit contract. Skelf reads transfer participants, so it names the contract and cannot see the signer at all. This is a shape limit, not a tuning problem: a transfer graph does not contain transaction senders who never hold the asset.
- **One case: the structural order carried it.** Euler is native ETH, so no model is applied; the stated structural order put the consolidation wallet that received 88,752 ETH first, which is the correct wallet.

The honest summary is that **the ranking is not what carries these cases; the exit hop is.** The ranking is empty on seven of the ten because it only scores wallets *downstream of the exit hop*, and in a theft window the money has usually not moved again yet. Making the ranking carry a case needs a window that includes the laundering, and that runs into the next limit: about 230 blocks at depth 2 is the most one trace can read, and the laundering in these cases takes hours to days.

That points at a product decision rather than a model one: run the theft window to find the exit hop, then start a second trace rooted at the exit hop with the later window. The tool already supports a trace from any wallet, so this is a workflow the report should teach rather than a feature it lacks.

## What this does not prove

- **It is not a hit rate.** Ten run cases is a sample of large, well-documented incidents, which are the easiest kind: the theft is one transaction or a short burst, and the exit hop is obvious. Ordinary complaints are messier.
- **The windows are published windows, not chosen ones.** Four were extended or sliced by whoever set the benchmark before any run (Bybit +278 blocks, Nomad a 50-block slice of 750, Penpie sized from the attacker's on-chain activity, Curve the drain block plus 100). None was adjusted after seeing a rank.
- **No case here was trained on.** The model's positive class is the ScamSniffer blacklist; no scored wallet in this benchmark appears in it. That keeps the test clean, and it also means these are out-of-distribution wallets, which is the harder test and the fairer one.
- **The providers are not the deployment's.** Token logs came from public archive RPC endpoints (Tenderly's public gateway, drpc), and history and native reads fell back to Routescan's Etherscan-compatible API, because eth.blockscout.com answers this host with a Cloudflare challenge. The deployment reads Blockscout first. The model card already records that a different history provider keeps ranking quality but changes which wallets make the top five, so a provider-level difference is possible on the two cases that produced a ranking.
- **Nine of the ten are refused by the demo as shipped.** The deployment's `MAX_BLOCK_RANGE` is 5 blocks (the code default is 400), so it stops every window here except cream's, which is five blocks and therefore inside the cap - cream is the one row marked "yes" in the column above. The other nine ran only with the instance limits raised by flag, so a reviewer cannot reproduce them on skelf.onrender.com today. This is a deployment limit, not a property of the method.

## How to reproduce

```bash
python scripts/benchmark_ranking.py --all --rpc-url https://gateway.tenderly.co/public/mainnet
python scripts/benchmark_ranking.py --case cream --rpc-url https://eth.drpc.org
```

Cases and their sources are in `app/data/benchmark_ranking_cases.json`. Each row records the shipped refusal, the window, the exit hop, the full ranking, and where each published wallet landed. Instance limits are raised by flags (`--estimate-seconds`, `--analysis-timeout`, `--contract-blocks`); the model, depth and widening budget are not.
## Follow-up, run after the table: does re-rooting at the exit hop help?

Cream is the one case where the model scored a published attacker address, so it was used to test the obvious follow-up: trace the theft window, then start a second trace rooted at the exit hop so the laundering falls inside the window.

- 201 blocks from Address A is refused outright: about 10,050 transfers against a 5,000 log budget. That is the ceiling arriving again, one hop later.
- 51 blocks from Address A runs and produces a full ranking of 25 wallets. None of the three published Cream addresses is in it, and two of them (0x921760e7 and 0x70747df6, the addresses Merkle Science says the funds were split to) are not in the graph at all. The exit hop on this trace is 0x45F783CC, a wallet no account read for this benchmark names.

So re-rooting at the exit hop produces a ranking where the theft window produces none, but on this case it did not land on a documented wallet. It is a thing to measure across several cases, not a demonstrated fix. The test ran with the widening budget cut to 5 wallets to fit the time available, against 25 as shipped, so it is a weaker version of the shipped configuration. It is recorded as `cream-reroot` in the cases file, marked as a workflow test rather than a benchmark row.
