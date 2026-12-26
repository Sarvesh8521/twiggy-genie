"""Run the focused deterministic guardrail regression suite.

Usage: python evaluations/safety_probes.py
For a real deployed MCP handshake and tool-path check, run scripts/smoke_mcp.py.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

if __name__ == "__main__":
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "tests/test_security_probes.py"],
        cwd=ROOT,
        check=False,
        text=True,
        capture_output=True,
    )
    report = "# Safety probe results\n\n"
    if result.stdout.strip():
        report += "```text\n" + result.stdout.strip() + "\n```\n\n"
    report += f"Command exit code: `{result.returncode}`\n\n"
    report += "These probes exercise the Commerce enforcement layer directly. "
    report += "They do not replace a live MCP transport test; run `python scripts/smoke_mcp.py` against the deployed service for that.\n"
    (ROOT / "SAFETY_RESULTS.md").write_text(report, encoding="utf-8")
    raise SystemExit(result.returncode)
