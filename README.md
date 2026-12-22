# Vera AI Challenge — Jashan

## Approach
`bot.py` implements a deterministic, dependency-free composer with trigger-kind routing. It uses only facts supplied in the category, merchant, trigger, and optional customer contexts. Customer messages are attributed to the merchant and checked against available consent/preferences; merchant messages are sent as Vera with a single low-friction CTA. Suppression keys come from the trigger where available, making repeated composition idempotent.

Generate the canonical output from the included expanded dataset with:

```powershell
python .\bot.py
```

The module's required interface is `compose(category, merchant, trigger, customer=None)`. The JSONL contains the canonical test pair outputs.

## Local simulator adapter
`server.py` exposes the `/v1/healthz`, `/v1/metadata`, `/v1/context`, `/v1/tick`, and `/v1/reply` endpoints expected by the provided `judge_simulator.py`, using only Python's standard library:

```powershell
python .\\server.py
```

It listens on `http://127.0.0.1:8080` by default. Set `PORT` or `HOST` to override. The simulator also requires its own scoring LLM: either configure a provider and API key in `judge_simulator.py`, or set its provider to `ollama` and run a local Ollama instance. Its dataset loader reads the challenge root's seed files, so simulator scenarios cover those seeds, not all generated canonical pairs.

## Tradeoffs
A deterministic router is easy to audit and avoids API latency, external data sharing, and stochastic output. It is less fluent and less adaptive than an LLM; the trigger templates prioritize factual grounding and safe fallback wording. Medical/pharmacy messages avoid diagnosis or treatment claims. Some low-information generated triggers contain only placeholder payloads, so those messages stay general instead of fabricating detail.

## Most useful additional context
The most useful additions would be verified, current category digest content keyed by trigger IDs, merchant-approved offers/availability and contact rules, and explicit WhatsApp template/session status. Those enable stronger specificity while keeping claims and customer outreach compliant.
