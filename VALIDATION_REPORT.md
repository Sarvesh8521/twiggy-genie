# Validation report for the consolidated archive

Validation was performed in the local packaging environment on 26 December 2026.

## Passed checks

- `python -m compileall -q .` — passed.
- Targeted non-MCP test selection:
  `python -m pytest -q tests/test_system.py tests/test_memory.py tests/test_security_probes.py tests/test_language.py -k 'not eval_token_contract_shape_and_fresh_user and not mcp_has_all_typed_tools'`
  — 38 passed, 2 deselected.
- `SAFETY_RESULTS.md` records the Commerce safety probe run — 11 passed.
- Dataset counts: 120 restaurants, 3,000 dishes and 40 sample intents (both CSV and JSON data files are present).
- The five supplied dataset data files match the official dataset archive used for this project.

## Blocked checks (environment limitation)

A full `python -m pytest -q` was attempted. It reported 38 passed, 3 failed and 2 errors. The affected tests could not import `httpx2`; the package is declared in `requirements.txt` as `httpx2==2.13.1`, alongside `mcp==2.3.0`, but those dependencies were not installed in the offline packaging environment and could not be fetched. The failures/errors are import/environment blockers, not observed assertion failures in those tests.

Consequently, the following have **not** been verified in this environment:

- Full MCP SDK import and Streamable HTTP handshake.
- Genie-to-MCP integration against a real local server.
- The `/api/eval/token` contract through a running HTTP application.
- The final 40-intent HTTP/MCP evaluation.
- A deployed live URL or a real external MCP client.

`EVAL_RESULTS.md` intentionally does not claim a measured success percentage for this consolidated source. The 38/40 figure from the earlier `new_one.zip` is historical only and is not the result for this archive.

## Required before competition submission

Extract the archive in an environment with internet access, install `requirements.txt`, run the complete test/evaluation commands in `SUBMISSION_CHECKLIST.md`, run the MCP smoke test against the deployed service, and update `EVAL_RESULTS.md` with actual final-build results. A ZIP alone cannot establish public-repository creation, hosting, or live-link availability.
