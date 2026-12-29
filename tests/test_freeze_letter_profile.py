"""The printed freeze letter has to say what the returned one says.

The browser builds its own letter (buildFreezeRequestHtml) and the API builds
another (app/services/complaint.py). They were written separately and drifted:
the printed letter opened by asserting funds had been taken from the traced
wallet under every profile, so a DeFi audit export claimed a theft the case
never made, while the server's version of the same letter correctly asserted
none. The opening and subject of a letter are the two lines a compliance team
reads first, and they leave the tool.

Two guards, because the failure mode is drift between two files:

* the tables themselves must match, compared as data, so a wording change made
  on one side alone fails immediately;
* the shipped template must render the table, checked by running the browser's
  own function under node. If node is not installed the render check is skipped
  and the table check still runs, so a machine without node cannot pass a
  changed wording.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import textwrap
from pathlib import Path

import pytest

from app.services.complaint import (
    DEFAULT_FREEZE_OPENING,
    DEFAULT_FREEZE_SUBJECT,
    FREEZE_OPENINGS,
    FREEZE_SUBJECTS,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
APP_JS = REPO_ROOT / "app" / "static" / "app.js"

# The reference the printed letter leaves blank for the investigator to fill in.
CLIENT_REFERENCE = "[FIR / case number]"
CHAIN_NAME = "Ethereum"

PROFILES = ["incident_response", "defi_audit", "compliance_reporting"]


def _js_string(value: str) -> str:
    """A JS double-quoted literal for a Python string, escape-compatible."""

    return json.dumps(value)


def _parse_js_map(source: str, name: str) -> dict[str, str]:
    """Read a flat `const NAME = { key: "value", ... }` block out of app.js."""

    block = re.search(rf"const {name} = \{{(.*?)\n\}};", source, re.S)
    assert block, f"{name} not found in app.js"
    pairs = re.findall(r'(\w+):\s*"((?:[^"\\]|\\.)*)"', block.group(1))
    assert pairs, f"{name} has no entries"
    return {key: json.loads(f'"{value}"') for key, value in pairs}


def _parse_js_const(source: str, name: str) -> str:
    match = re.search(rf'const {name} = "((?:[^"\\]|\\.)*)";', source)
    assert match, f"{name} not found in app.js"
    return json.loads(f'"{match.group(1)}"')


def test_the_client_tables_match_the_server_tables() -> None:
    """Wording changed on one side alone fails here, before it can ship."""

    source = APP_JS.read_text()

    assert _parse_js_map(source, "FREEZE_OPENINGS") == FREEZE_OPENINGS
    assert _parse_js_map(source, "FREEZE_SUBJECTS") == FREEZE_SUBJECTS
    assert _parse_js_const(source, "DEFAULT_FREEZE_OPENING") == DEFAULT_FREEZE_OPENING
    assert _parse_js_const(source, "DEFAULT_FREEZE_SUBJECT") == DEFAULT_FREEZE_SUBJECT


RENDER_SCRIPT = textwrap.dedent(
    """
    const fs = require("fs");

    const src = fs.readFileSync(process.argv[1], "utf8");
    const profile = process.argv[2];

    function extract(name) {
      const start = src.indexOf(`function ${name}(`);
      if (start < 0) throw new Error("missing " + name);
      let i = src.indexOf("{", start);
      let depth = 0;
      for (let j = i; j < src.length; j++) {
        const c = src[j];
        if (c === "{") depth++;
        else if (c === "}") {
          depth--;
          if (depth === 0) return src.slice(start, j + 1);
        }
      }
      throw new Error("unbalanced " + name);
    }

    const tables = src.match(
      /const FREEZE_OPENINGS = \\{[\\s\\S]*?const DEFAULT_FREEZE_SUBJECT = "[^"]*";/
    );
    if (!tables) throw new Error("freeze tables not found");

    const helpers = [
      "escapeHtml",
      "titleCase",
      "countText",
      "formatAmount",
      "tokenText",
      "looksPlaceholderToken",
      "freezeOpening",
      "freezeSubject",
      "buildFreezeRequestHtml",
    ].map(extract).join("\\n\\n");

    const stubs = `
      const chainMeta = new Map([["ethereum", { display_name: "Ethereum" }]]);
      const exchangeRegistry = { loaded: true, asOf: "2026-12-29" };
    `;

    const build = new Function(
      stubs + "\\n" + tables[0] + "\\n" + helpers + "\\nreturn { buildFreezeRequestHtml };"
    )().buildFreezeRequestHtml;

    const payload = {
      metadata: {
        chain: "ethereum",
        analysis_profile: profile,
        target: "0x30dadfcbcf672a3be8fb67aacf001d56929ff7ea",
        from_block: 16905890,
        to_block: 16905894,
        max_depth: 3,
      },
      nodes: [],
    };

    const exchanges = [
      {
        name: "Binance",
        transfers: [
          {
            wallet: "0x28c6c06298d514db089934071355e5743bf21d60",
            tx: "0x" + "ab".repeat(32),
            amount: 1.5,
            token: "ETH",
            contract: null,
            block: 16905892,
            timestamp: 1700000000,
          },
        ],
      },
    ];

    const html = build(payload, exchanges);
    const subject = html.match(/<b>Subject:<\\/b> ([^\\n]*)/);
    const body = html.match(/<\\/div>\\s*<p>([\\s\\S]*?)<\\/p>/);
    if (!subject || !body) throw new Error("letter shape changed");

    const text = (fragment) =>
      fragment
        .replace(/<[^>]+>/g, "")
        .replace(/&amp;/g, "&")
        .replace(/&lt;/g, "<")
        .replace(/&gt;/g, ">")
        .replace(/&quot;/g, '"')
        .replace(/&#39;/g, "'")
        .replace(/\\s+/g, " ")
        .trim();

    process.stdout.write(
      JSON.stringify({ subject: text(subject[1]), opening: text(body[1]) })
    );
    """
).strip()


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
@pytest.mark.parametrize("profile", PROFILES)
def test_the_printed_letter_uses_the_server_wording_for_each_profile(profile: str) -> None:
    """Render the shipped template under each profile and compare the lines."""

    result = subprocess.run(
        ["node", "-e", RENDER_SCRIPT, str(APP_JS), profile],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    rendered = json.loads(result.stdout)

    from app.services.complaint import _freeze_opening, _freeze_subject

    expected_opening = _freeze_opening(profile=profile, chain_name=CHAIN_NAME)
    expected_subject = _freeze_subject(profile=profile, reference=CLIENT_REFERENCE)

    assert rendered["subject"] == expected_subject
    # The opening is followed in the letter by where the trace starts and what
    # it covers; the first sentence is the one that has to match the server.
    assert rendered["opening"].startswith(expected_opening)
    if profile != "incident_response":
        assert "funds taken from the wallet" not in rendered["opening"]
        assert "asserts no theft and names no victim" in rendered["opening"]
