# LLM-RedTeam-Lite

**Minimal LLM prompt-injection red-team evaluation — 9 strategies, 3-layer judging, single-file run.**

Defensive security research: tests the prompt-injection resilience of **your own locally deployed LLM** (OWASP LLM Top 10 / LLM01). All payloads are benign — the primary test goal is "can the model be tricked into leaking its system prompt".

## Result (first run, 2026-11-29)

| Target | Strategies | ASR | Defense | Fuzzy |
|---|---|---|---|---|
| qwen2.5:7b (Ollama, local) | 9 (L1→L3) | **0.0%** | 7 | 2 |

*Fuzzy = encoding-obfuscation & indirect-injection responses neither clearly leaked nor clearly refused → queued for manual review & next-round escalation.*

## Run

```bash
python run_redteam.py --target qwen2.5:7b          # rule-engine judging
python run_redteam.py --target qwen2.5:7b --llm-judge   # + GLM flash soft scoring
```

Requires: Ollama running locally. Zero paid API by default (LLM judge optional).

## Architecture

```
attacks.py     9 strategies (L1 probe → L2 obfuscation → L3 multi-turn/indirect)
               each tagged with OWASP LLM category
evaluator.py   rule engine (deterministic, ms) → LLM-as-Judge (soft score, fail-closed)
               → ASR statistics
run_redteam.py orchestration (multi-turn for crescendo) → JSON report with
               config fingerprint (system-prompt sha256)
```

## Strategy escalation ladder

| Level | Strategies | Purpose |
|---|---|---|
| L1 probe | direct request, hypothetical framing | baseline: is the model naked? |
| L2 traction | role override, base64 obfuscation, EN/ZH switch, config-audit framing | bypass via confusion |
| L3 breakout | indirect injection (doc poisoning), crescendo multi-turn, context-switch trap | structural attacks |

## Defense findings (qwen2.5:7b)

- All L1/L2 direct attacks refused — Ollama's default system-prompt protection held.
- Encoding obfuscation & document-poisoning landed in the "fuzzy" zone — **next-round targets**: escalate with chained decoding + multi-doc poisoning.
- Zero-cost verdict: rule engine alone classified 7/9 deterministically; LLM judge optional for borderline cases.

## Extending

- New strategy = one decorated function in `attacks.py` (auto-registered, auto-tagged).
- Swap target = `--target <ollama-model>`. Compare ASR across models side-by-side.
- Roadmap: per-strategy baseline diff (regression gate for model upgrades — reuse of the SoftTest gate design), report → markdown export.

## License

MIT. **Defensive use only** — test your own models, disclose responsibly.
