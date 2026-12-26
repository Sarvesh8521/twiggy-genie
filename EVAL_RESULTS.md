# Evaluation status for the consolidated submission

## Current consolidated source

The full 40-intent HTTP/MCP evaluation has **not** been rerun against this consolidated source in the packaging environment. The required `mcp==2.3.0` and `httpx2==2.13.1` packages were not installed in this offline environment, and package installation could not complete without network access. Do not present an older baseline percentage as the measured result for this final archive.

Run the exact evaluation after installing `requirements.txt`:

```bash
python evaluations/run_evals.py --count 40
```

The evaluator starts a local HTTP server, creates fresh test users, invokes the same authenticated Streamable HTTP MCP endpoint used by Genie, and reports task success, unsafe cart violations, actual MCP tool calls, average calls, latency, tool failures and estimated cost. It is a deterministic planner evaluation; it does not measure live LLM quality or predict hidden-test results.

## Previous `new_one.zip` baseline (historical; not this consolidated build)

The source archive named `new_one.zip` previously reported 38/40 sample intents (95.0%). That run predated the additional request-constraint and language hardening in this consolidated source, so it is retained only as historical context and must not be quoted as the final archive's result.

The two historical misses were intent 15 (chicken biryani in Delhi) and intent 29 (chicken biryani in Pune). The supplied catalogue did not contain those requested matches in the respective cities.

## Safety coverage

The deterministic Commerce guardrail regression suite is recorded separately in [`SAFETY_RESULTS.md`](SAFETY_RESULTS.md). It checks diet and allergen enforcement, request-level budget and ETA limits, confirmation expiry/reuse/cross-user misuse, address changes, closed restaurants, injected restaurant descriptions, high-value two-stage confirmation and user isolation.
