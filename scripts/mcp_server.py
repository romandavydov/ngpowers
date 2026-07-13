#!/usr/bin/env python3
import os
import sys
import subprocess

try:
    from mcp.server.fastmcp import FastMCP
except ImportError:
    print("\n[NGPowers MCP] ERROR: The 'mcp' SDK is not installed.", file=sys.stderr)
    print("[NGPowers MCP] To run this server, please install it: pip install mcp\n", file=sys.stderr)
    sys.exit(1)

# Initialize FastMCP Server
mcp = FastMCP("ngpowers-triage")

project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))

def run_script(script_path, args=[]):
    full_path = os.path.join(project_root, script_path)
    if not os.path.exists(full_path):
        return f"Error: Script not found at {script_path}"
    
    cmd = [sys.executable, full_path] + args
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        return f"Execution Error:\nStdout: {res.stdout}\nStderr: {res.stderr}"
    return res.stdout

@mcp.tool()
def triage_go(command: str, package: str = "./...") -> str:
    """
    Triage Go compilation, linting, or tests.
    :param command: Either 'build', 'lint', or 'test'.
    :param package: Go package target.
    """
    return run_script(".ngpowers/skills/ngpowers-go/scripts/triage_go.py", [command, package])

@mcp.tool()
def triage_frontend(command: str) -> str:
    """
    Triage Next.js/React frontend compilation or linting.
    :param command: Either 'build' or 'lint'.
    """
    return run_script(".ngpowers/skills/ngpowers-frontend/scripts/triage_frontend.py", [command])

@mcp.tool()
def triage_security(command: str) -> str:
    """
    Triage security audits (gosec, npm-audit, trivy).
    :param command: Either 'gosec', 'npm-audit', or 'trivy'.
    """
    return run_script(".ngpowers/skills/ngpowers-go-security-scanner/scripts/triage_security.py", [command])

@mcp.tool()
def triage_qa(command: str) -> str:
    """
    Triage QA test runner (playwright, go-test).
    :param command: Either 'playwright' or 'go-test'.
    """
    return run_script(".ngpowers/skills/ngpowers-webapp-testing/scripts/triage_qa.py", [command])

@mcp.tool()
def manage_worktree(command: str, branch: str) -> str:
    """
    Manage isolated workspaces using Git Worktree.
    :param command: Either 'add', 'remove', or 'list'.
    :param branch: Branch name for workspace.
    """
    return run_script(".ngpowers/scripts/manage_worktree.py", [command, branch])

if __name__ == "__main__":
    # Start FastMCP server (stdin/stdout transport by default)
    mcp.run()
