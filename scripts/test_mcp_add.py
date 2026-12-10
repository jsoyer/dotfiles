#!/usr/bin/env python3
"""Tests for dot_local/bin/executable_mcp-add and the proxmox-mcp-add wrapper (fake $HOME)."""

import datetime
import json
import stat
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

BIN = Path(__file__).resolve().parent.parent / "dot_local/bin"
TOOL = BIN / "executable_mcp-add"
WRAPPER = BIN / "executable_proxmox-mcp-add"
KEY = "s3cret-key"


class McpAdd(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.h = Path(self.tmp.name)
        self.bin = self.h / "fakebin"
        self.bin.mkdir()
        (self.h / ".claude.json").write_text("{}")
        (self.h / ".codex").mkdir()
        (self.h / ".config/opencode").mkdir(parents=True)
        (self.h / ".config/opencode/opencode.json").write_text('{"mcp": {}}')
        (self.h / ".gemini").mkdir()
        (self.h / ".cursor").mkdir()
        (self.h / ".copilot").mkdir()
        (self.h / ".omp/agent").mkdir(parents=True)
        (self.h / ".vibe").mkdir()
        (self.h / ".vibe/config.toml").write_text('model = "x"\nmcp_servers = []\n')
        (self.h / ".hermes").mkdir()
        (self.h / ".hermes/config.yaml").write_text(
            'model: x\nmcp_servers:\n  other:\n    url: "u"\n'
        )
        (self.h / ".grok").mkdir()
        (self.h / ".grok/config.toml").write_text("")

    def tearDown(self):
        self.tmp.cleanup()

    def env(self, **extra):
        e = {
            "HOME": str(self.h),
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "MCP_NAME": "obsidian-jsoyer",
            "MCP_URL": "https://obsidian-mcp.example.ts.net/jsoyer/mcp",
        }
        e.update(extra)
        return e

    def run_tool(self, *args, key=KEY, tool=TOOL, **env):
        return subprocess.run(
            [sys.executable, str(tool), *args],
            input=key,
            env=self.env(**env),
            capture_output=True,
            text=True,
        )

    def test_adds_everywhere_then_idempotent(self):
        r = self.run_tool()
        self.assertEqual(r.returncode, 0, r.stderr)
        url = "https://obsidian-mcp.example.ts.net/jsoyer/mcp"
        env_var = "MCP_OBSIDIAN_JSOYER_TOKEN"
        claude = json.loads((self.h / ".claude.json").read_text())["mcpServers"][
            "obsidian-jsoyer"
        ]
        self.assertEqual(
            claude,
            {"type": "http", "url": url, "headers": {"Authorization": f"Bearer ${{{env_var}}}"}},
        )
        codex = tomllib.loads((self.h / ".codex/config.toml").read_text())
        self.assertEqual(
            codex["mcp_servers"]["obsidian-jsoyer"],
            {"url": url, "bearer_token_env_var": env_var},
        )
        oc = json.loads((self.h / ".config/opencode/opencode.json").read_text())
        self.assertEqual(
            oc["mcp"]["obsidian-jsoyer"],
            {
                "type": "remote",
                "url": url,
                "headers": {"Authorization": f"Bearer {{env:{env_var}}}"},
                "enabled": True,
            },
        )
        gemini = json.loads((self.h / ".gemini/settings.json").read_text())["mcpServers"][
            "obsidian-jsoyer"
        ]
        self.assertEqual(
            gemini,
            {"httpUrl": url, "headers": {"Authorization": f"Bearer ${{{env_var}}}"}},
        )
        copilot = json.loads((self.h / ".copilot/mcp-config.json").read_text())[
            "mcpServers"
        ]["obsidian-jsoyer"]
        self.assertEqual(
            copilot,
            {
                "type": "http",
                "url": url,
                "headers": {"Authorization": f"Bearer ${{{env_var}}}"},
                "tools": ["*"],
            },
        )
        omp = json.loads((self.h / ".omp/agent/mcp.json").read_text())["mcpServers"][
            "obsidian-jsoyer"
        ]
        self.assertEqual(
            omp,
            {"type": "http", "url": url, "headers": {"Authorization": f"Bearer ${{{env_var}}}"}},
        )
        grok = tomllib.loads((self.h / ".grok/config.toml").read_text())
        self.assertEqual(
            grok["mcp_servers"]["obsidian-jsoyer"],
            {"url": url, "bearer_token_env_var": env_var},
        )
        vibe = tomllib.loads((self.h / ".vibe/config.toml").read_text())
        self.assertEqual(
            vibe["mcp_servers"],
            [
                {
                    "url": url,
                    "name": "obsidian-jsoyer",
                    "transport": "streamable-http",
                    "auth": {"type": "static", "api_key_env": env_var},
                }
            ],
        )  # [] replaced
        hermes = (self.h / ".hermes/config.yaml").read_text()
        self.assertIn(
            "mcp_servers:\n  obsidian-jsoyer:\n", hermes
        )  # inserted in the block
        self.assertIn(f'Authorization: "Bearer ${{{env_var}}}"', hermes)
        self.assertIn("  other:\n", hermes)  # existing entry kept
        self.assertEqual(hermes.count("mcp_servers:"), 1)
        # Cursor keeps literal token (0600) because GUI-launched Cursor may not inherit shell env.
        cursor = json.loads((self.h / ".cursor/mcp.json").read_text())["mcpServers"][
            "obsidian-jsoyer"
        ]
        self.assertEqual(
            cursor,
            {"url": url, "headers": {"Authorization": f"Bearer {KEY}"}},
        )
        self.assertIn("literal", r.stdout)
        # No env-capable client config may contain the literal token.
        for rel in (
            ".claude.json",
            ".codex/config.toml",
            ".config/opencode/opencode.json",
            ".gemini/settings.json",
            ".copilot/mcp-config.json",
            ".omp/agent/mcp.json",
            ".grok/config.toml",
            ".vibe/config.toml",
            ".hermes/config.yaml",
        ):
            self.assertNotIn(KEY, (self.h / rel).read_text(), rel)
        for rel in (
            ".claude.json",
            ".codex/config.toml",
            ".config/opencode/opencode.json",
            ".gemini/settings.json",
            ".cursor/mcp.json",
            ".copilot/mcp-config.json",
            ".omp/agent/mcp.json",
            ".grok/config.toml",
            ".vibe/config.toml",
            ".hermes/config.yaml",
        ):
            self.assertEqual(stat.S_IMODE((self.h / rel).stat().st_mode), 0o600, rel)
        kd = self.h / ".config/mcp-keys"
        self.assertEqual(
            (kd / "obsidian-jsoyer.key").read_text(), KEY
        )  # no trailing newline
        self.assertEqual((kd / "obsidian-jsoyer.url").read_text(), url)
        self.assertEqual(stat.S_IMODE(kd.stat().st_mode), 0o700)
        self.assertEqual(
            stat.S_IMODE((kd / "obsidian-jsoyer.key").stat().st_mode), 0o600
        )
        stamp = datetime.date.today().strftime("%Y%m%d")
        self.assertEqual(
            (self.h / f".claude.json.bak-mcp-obsidian-jsoyer-{stamp}").read_text(), "{}"
        )
        r2 = self.run_tool()
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertNotIn("added", r2.stdout)
        self.assertIn("keyfile   present", r2.stdout)

    def test_check_changes_nothing(self):
        before = (self.h / ".claude.json").read_text()
        r = self.run_tool("--check", key="")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("MISSING", r.stdout)
        self.assertEqual((self.h / ".claude.json").read_text(), before)
        self.assertFalse((self.h / ".config/mcp-keys").exists())

    def test_no_key_refused(self):
        r = self.run_tool(key="")
        self.assertNotEqual(r.returncode, 0)

    def test_missing_name_refused(self):
        r = subprocess.run(
            [sys.executable, str(TOOL)],
            input=KEY,
            capture_output=True,
            text=True,
            env={"HOME": str(self.h), "PATH": "/usr/bin:/bin"},
        )
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("MCP_NAME", r.stderr)

    def test_chezmoi_managed_opencode_left_to_the_template(self):
        cz = self.bin / "chezmoi"
        cz.write_text('#!/bin/sh\n[ "$1" = source-path ] && exit 0\nexit 1\n')
        cz.chmod(0o755)
        r = self.run_tool()
        self.assertIn("managed by chezmoi", r.stdout)
        oc = json.loads((self.h / ".config/opencode/opencode.json").read_text())
        self.assertNotIn("obsidian-jsoyer", oc["mcp"])
        self.assertTrue((self.h / ".config/mcp-keys/obsidian-jsoyer.key").exists())

    def test_invalid_names_refused(self):
        for name in ("../evil", "a.b", "A", "x/y", ""):
            r = self.run_tool(MCP_NAME=name)
            self.assertNotEqual(r.returncode, 0, name)
        self.assertFalse((self.h / ".config/mcp-keys").exists())
        self.assertEqual((self.h / ".claude.json").read_text(), "{}")

    def test_unsafe_key_or_url_refused_before_any_write(self):
        before = (self.h / ".hermes/config.yaml").read_text()
        for kw in (
            {"key": 'ab"cd'},
            {"key": "ab\\cd"},
            {"key": "ab cd"},
            {"MCP_URL": 'https://x.ts.net/"evil'},
            {"MCP_URL": "ftp://x/mcp"},
        ):
            key = kw.pop("key", KEY)
            r = self.run_tool(key=key, **kw)
            self.assertNotEqual(r.returncode, 0, kw or key)
            self.assertNotIn(KEY, r.stderr)
        self.assertEqual((self.h / ".hermes/config.yaml").read_text(), before)
        self.assertEqual((self.h / ".claude.json").read_text(), "{}")
        self.assertFalse((self.h / ".config/mcp-keys").exists())

    def test_no_key_message_names_mcp_key(self):
        r = self.run_tool(key="")
        self.assertIn("MCP_KEY", r.stderr)
        self.assertNotIn("set PROXMOX_MCP_KEY)", r.stderr)

    def test_hermes_same_url_other_name(self):
        url = "https://obsidian-mcp.example.ts.net/jsoyer/mcp"
        (self.h / ".hermes/config.yaml").write_text(
            f'mcp_servers:\n  other:\n    url: "{url}"\n'
        )
        r = self.run_tool()
        self.assertIn("hermes    added", r.stdout)
        r = self.run_tool()
        self.assertIn("hermes    present", r.stdout)

    def test_proxmox_wrapper(self):
        r = self.run_tool(
            tool=WRAPPER,
            MCP_NAME="ignored",
            PROXMOX_MCP_URL="https://proxmox-mcp.x.ts.net/mcp",
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        claude = json.loads((self.h / ".claude.json").read_text())["mcpServers"]
        self.assertIn("proxmox", claude)
        self.assertNotIn("ignored", claude)
        self.assertEqual(claude["proxmox"]["url"], "https://proxmox-mcp.x.ts.net/mcp")


if __name__ == "__main__":
    unittest.main(verbosity=1)
