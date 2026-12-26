# Final submission checklist

This repository is the consolidated Twiggy Genie source package. Complete the checks below after extracting it into a clean environment and before sharing the public repository/live URL.

## 1. Install and run locally

Use Python 3.11 or newer:

```bash
python -m venv .venv
# Windows PowerShell: .venv\\Scripts\\Activate.ps1
# macOS/Linux: source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
cp .env.example .env   # optional; set AUTH_SECRET and provider values in your shell
uvicorn main:app --reload
```

Open `http://127.0.0.1:8000`, create a user and test a normal order. Set `LLM_API_KEY`, `LLM_BASE_URL` and `LLM_MODEL` only when using an OpenAI-compatible model provider. Without those values the deterministic planner is used.

## 2. Run tests and evaluations

```bash
python -m pytest -q
python evaluations/safety_probes.py
python evaluations/run_evals.py --count 40
```

The complete pytest suite and HTTP/MCP evaluation require every dependency in `requirements.txt`, including `mcp==2.3.0` and `httpx2==2.13.1`. Do not treat the offline packaging-environment test subset as a full integration pass.

## 3. Verify the MCP endpoint

Start the application, then in a second terminal:

```bash
# PowerShell
$env:TWIGGY_URL = 'http://127.0.0.1:8000'
python scripts/smoke_mcp.py
```

For a deployed service, use its HTTPS URL instead. The smoke test checks unauthenticated rejection, authenticated tool discovery, core tool calls, two-stage high-value confirmation, tracking and cancellation. Also connect MCP Inspector or another compatible client to `/mcp` with a bearer token obtained from `POST /api/eval/token`.

## 4. Deploy and verify the public submission

- Push the contents of this folder to the root of a **public** GitHub repository created within the competition's allowed window.
- Create the Render service from `render.yaml` or configure the equivalent settings manually.
- Keep the persistent disk enabled; the SQLite database is stored at `/var/data/twiggy.sqlite3` in the supplied Render configuration.
- Set a strong `AUTH_SECRET`. Add `LLM_API_KEY`, `LLM_BASE_URL` and `LLM_MODEL` if live LLM mode is part of the demo.
- Confirm `/health`, `POST /api/eval/token`, authenticated REST calls and `/mcp` tool discovery on the deployed URL.
- Run `python scripts/smoke_mcp.py` against the deployed URL.
- Run the 40-intent evaluation against the final deployed/source version and update `EVAL_RESULTS.md` with the actual output. Do not reuse an earlier archive's percentage as the result for this build.
- Record the public GitHub URL and deployed live URL in the competition submission form.

## 5. Walkthrough evidence

Demonstrate a normal multi-turn order, a dish swap, an allergen/diet rejection, a closed restaurant, a cart preview, both confirmation stages for an order above ₹2,000, MCP tool discovery from a real client, live order tracking, preference-based reorder and the evaluation output. Explain one real evaluation failure and the change made in response.

## Known scope limitations

- Group ordering is an optional bonus and is not implemented.
- Hindi/Romanized Hinglish parsing covers common food-ordering phrases, not unrestricted translation or general-purpose language understanding.
- Delivery ETA uses preparation time plus a straight-line distance estimate; it is not based on live road traffic.
- Deployment and external MCP-client verification must be performed using the final public URL; they cannot be established by inspecting a ZIP archive.
