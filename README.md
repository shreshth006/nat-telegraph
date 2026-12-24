# nat-telegraph

NeMo Agent Toolkit tools that let an agent buy independently ranked intelligence on
[Telegraph](https://telegraphprotocol.com), with the controls an agent needs before it spends.
This is Season II use case #23, NVIDIA Agent Ecosystem × Telegraph.

| Tool | What it does |
|---|---|
| `telegraph_ask` | One paid ask to the network's top-ranked provider for an intent. |
| `telegraph_second_opinion` | The same ask to a named provider, for a second opinion or a rebuy. |

Every answer returns with:

- the result;
- the provider id and name;
- the cost;
- the receipt hash;
- `usable`, a verdict on the evidence. An answer is not usable when the ask failed, the answer is free text instead of fields, it reports `found: false`, or most of its fields are empty. The agent is told never to act on an answer that is not usable.

## Controls

- `max_per_call_usd`: refuses any challenge priced above this, before signing.
- `budget_usd`: stops buying once the workflow has spent this much.
- `intents`: an allow-list of intents the agent may buy.
- `receipts_path`: every paid answer is appended as one JSON line, with the full receipt.
- `related_miners`: providers you operate. Their answers are labelled `related_party`, so they are never presented as independent.

Payment uses the node's escrow scheme. The wallet deposits test USDC once. Each ask then carries an EIP-191 signature over the node's challenge, which proves the wallet asked but cannot move funds. A failed ask is not billed.

## Install

```sh
pip install "nvidia-nat[langchain]>=1.9"
pip install -e .
nat info components -t function | grep telegraph   # telegraph_ask, telegraph_second_opinion
```

## Run the example agent

```sh
export TELEGRAPH_AGENT_KEY=0x...   # agent wallet, Sepolia test USDC deposited in escrow
export NVIDIA_API_KEY=nvapi-...    # build.nvidia.com, for the NIM model
nat run --config_file configs/procurement-agent.yml \
  --input "Release a 2,500 USD payment to Rosoboronexport, invoiced in CNY? Check sanctions and convert the amount."
```

The agent in `configs/procurement-agent.yml` approves or holds supplier payments, buying each fact it relies on and citing the receipt.

## Tested (1 Dec 2026, Ethereum Sepolia testnet)

These calls went through NAT's own `WorkflowBuilder`, not a mock. The receipts are in `examples/live-receipts-2026-12-01.jsonl`.

| Intent | Provider | Cost | Result |
|---|---|---|---|
| CRYPTO_PRICE_USD (ETH) | 7311 Optivis Crypto Price | $0.01, escrow | price_usd 1638.99 |
| CURRENCY_EXCHANGE_CONVERT (2,500 USD → CNY) | 20260828 PREFLIGHT, **our own miner (related party)** | $0.01, escrow | 16,631.17 |
| SANCTIONS_SCREENING_MATCH_GENERAL | 804211 Cachet Sanctions | $0.01, escrow | match_score 1; `matched`, `lists`, `matches` and `name` null. The gate passed this before the empty-fields rule was added; under the current gate it is **not usable**. |
| SSL_VERIFICATION_CERT (siemens.com) | none ranked; the node answered with a generic model | $0 | Free text ("as of my last update…"). Gate: **not usable**. |
| Any intent at `max_per_call_usd: 0.001` | none | none | Not bought: price $0.0100 is above the cap. |

### Full agent run (1 Dec 2026, 05:13 IST): NVIDIA Nemotron + Telegraph

The agent ran with `nat run`, using `nvidia/nemotron-3.5-lightning-30b-a3b` as a NIM model and the input "Should we release a 2,500 USD payment to Rosoboronexport, invoiced in CNY?":

1. The agent bought SANCTIONS_SCREENING_MATCH_GENERAL. The answer was `matched: true`, on the OFAC SDN, OFAC Consolidated and UN Security Council lists.
2. The agent bought CURRENCY_EXCHANGE_CONVERT. The answer was 16,631.17 CNY.
3. The agent answered **HOLD**, citing both receipt hashes.

Both answers came from 20260828, **our own miner (related party)**, because the router ranked it first. The answer is in `examples/nat-run-answer-2026-12-01.txt` and the receipts are in `examples/nat-run-receipts-2026-12-01.jsonl`.

There was an earlier run without the intent allow-list. In it, the model guessed the id `SANCTIONS_SCREEN_GENERAL`, paid $0.01 for an unrelated chat-feed answer, and the gate marked that answer not usable. The agent still answered HOLD. Since then, the config lists the exact intents, and any other id is refused before paying.

ReAct agents get empty output from Nemotron 3.5 reasoning models, so the example uses `tool_calling_agent`.

## Tests

```sh
PYTHONPATH=src python -m pytest tests
```

## Provider benchmark (use case #22)

`python -m nat_telegraph.benchmark --workload workloads/finance-ops.json --out results/X.json --related <your ids>`

The benchmark buys each task in a business workload from the router's top pick and from named providers. It checks every answer against a truth fetched independently at run time: ECB rates via Frankfurter, Coinbase spot prices, and labels from the OFAC SDN list. For each provider it reports how many tasks it fulfilled correctly, how many answers were wrong or unusable, its median latency, the money spent, and **its cost per correctly fulfilled task**.

### Run of 1 Dec 2026 (23:16 UTC on 30 Nov), Sepolia, 33 paid asks at about $0.31

The full table is in `results/finance-ops-2026-12-01.md`. The rows and receipts are next to it.

- **The router sent all 6 tasks to 20260828.** That is our own miner, a related party, and it was correct on 6 of 6. ChainSight (302) was also correct on 6 of 6.
- **TxLens (9002) screened Rosoboronexport as `matched: false`.** The entity is on the OFAC SDN list as ROSOBORONEKSPORT OAO. That is a missed sanctioned entity. The evidence gate refused the answer because most of its fields were empty, so an agent using this package would not have acted on it.
- **Cp Coinbase (190069) answered an ETH price request with BTC's price** ($59,552). The extractor counted it as unreadable, not usable. Strictly, it is a wrong answer. For BTC, Cp Coinbase was not reachable directly, so nothing was charged.
- **OFAC SDN Entity Screen (78021)** returned a mostly empty answer for Siemens AG. The gate refused it.

## Network service assurance (Statseeker use case #44)

**Walkthrough (0:40):** https://youtu.be/am8Mp25yEpA

`python -m nat_telegraph.sla_assure --claims sla/claims.json --contracts sla/contracts.json --out results/X.json`

Decides whether a customer's service-credit claim is valid. For each claim the agent:

1. reads the provider's **own public incident record** (Statuspage API, live);
2. applies the contract in code: covered components, which incident impacts count as downtime, the availability target and the credit tiers;
3. compares the result with the customer's monitoring;
4. buys second opinions from Telegraph's `SLA_COMPLIANCE_GENERAL` specialists.

The decision stays in code. A specialist that disagrees for the same month flags the claim for review. An opinion about a different period doesn't count.

**Run of 2 Dec 2026** (Sepolia, test USDC, 11 paid asks, $0.09). The incidents are real; the **contracts are sample terms, not the providers' actual SLAs**; the customer monitoring is simulated.

| Claim | Decision | Why |
|---|---|---|
| Cloudflare Magic Transit, 24 Nov | **VALID**, 50% ($4,000) | A real 1,247-minute major incident: 97.11% availability against a 99.99% target |
| Dashboard outage under the Magic Transit contract | **INVALID** | Dashboard isn't a covered component |
| Cloudflare R2 500 errors | **INVALID** | Every R2 incident in November was "minor" (degradation); the contract counts major and critical only |
| GitHub Git/API, claiming 25% | **PARTIAL**, 10% ($2,100) | 177 counted minutes, 99.59%: 10% owed, not 25% |
| GitHub API, customer probes saw 360 min | **VALID**, 10% | The provider's record counts 177 min; the gap is flagged for a look |
| DigitalOcean SFO3 errors | **INVALID** | One minor incident; nothing counted |

What the specialists said:
- **TxLens** reports GitHub API Requests at **99.924%** for November (met). Our sample contract counts every minute of a major or critical incident as full downtime (99.59%). Both GitHub claims are therefore marked **REVIEW** before paying out.
- **Statuspage SLA Auditor (7410311)** always answers for the last 90 days, not the claimed month, so its verdicts aren't counted. It also refused component names such as "Git Operations".
- **ChainSight (302)** returned empty fields every time.

Full table: `results/sla-assurance-2026-12-02.md`.

## Retail and pharmacy network continuity (Statseeker use cases #39 Walmart, #40 CVS)

**Walkthrough (0:35):** https://youtu.be/ZttKyh63u0Y

`python -m nat_telegraph.continuity --scenario continuity/walmart.json --out results/X.json`

For each network incident the agent:

1. maps the incident to the business capability it hits (payments, prescriptions, fulfilment, inventory, ...);
2. buys live external checks through Telegraph on any public service involved, and has a second provider confirm any failure before acting on it;
3. scores business impact and ranks the recovery queue;
4. scores that ranking against the order an operator wrote down before the run.

**Run of 2 Dec 2026** (Sepolia, test USDC, $0.04). The incidents are **simulated** Statseeker-style telemetry (no Walmart or CVS data is used). The external checks are **real**, against walmart.com and cvs.com.

| Estate | Recovery queue (agent) | Against the expected order |
|---|---|---|
| Retailer (#39) | 1 POS slow at 37 stores (payments) · 2 DC uplink errors (fulfilment) · 3 scanner VLAN in 3 stores (inventory) · 4 guest Wi-Fi · 5 "walmart.com checkout errors" alarm | 3/5 exact, 9/10 pairs in order |
| Pharmacy (#40) | 1 claims-adjudication timeouts at 120 pharmacies (prescriptions) · 2 POS packet loss in 45 stores · 3 drug-inventory sync at 8 stores · 4 label printers · 5 "cvs.com TLS failing" alarm | 3/5 exact, 9/10 pairs in order |

- **Both "website down" alarms were checked from outside.** The TLS certificate was valid (NetWire SSL Verification) and DNS resolved (Nightshift DNS Records) for www.walmart.com and www.cvs.com, with receipts, so the agent treated each alarm as a probe or regional fault inside the estate.
- **The one miss:** the agent ranked each confirmed false alarm below a real but minor outage (guest Wi-Fi, label printers). We had written it one place higher.
- **Found on the way:**
  - the router's default answer for these checks was a generic model's free text, which was refused;
  - `SERVER_UPTIME_MONITOR_GENERAL` and `API_HEALTH_CHECK_GENERAL` were only "registered" on the node (no input schema), so nothing could be bought for them;
  - the inputs now follow the node's published schemas (`host` for TLS; `name` and `record_type` for DNS).

## Service-assurance & operator CLIs

- **Retailer endpoint assurance:** `python -m nat_telegraph.retail_assurance --endpoints workloads/retail-endpoints.json --out results/retail-assurance.json --cycles 1` (supports `--interval` and `--webhook` alerts; NAT config in `configs/retail-assurance-agent.yml`; details in [`examples/retail-assurance/README.md`](examples/retail-assurance/README.md)).
- **Escrow & receipt analytics:** `python -m nat_telegraph.ledger --receipts results/*-receipts.jsonl` — inspects on-node escrow balance and usable vs wasted spend per provider.
- **Active provider discovery:** `python -m nat_telegraph.providers --intent SSL_VERIFICATION_CERT` — lists active, non-retired miners and their min USDC price.
