"""Docker Sandboxes for teammates (`team.mode: sandbox` in sdlc.yaml).

Each teammate (dev-1, qa-1, designer, ...) gets its own Docker Sandbox: a small VM with its own clone of the repo
(clone mode), so it runs with no permission prompts and cannot touch the rest of this machine. The lead, the board,
the integration branch and every merge stay on this machine, exactly as in local mode:

  before a run   the agent's host worktree (its branch, as the lead prepared it) is published as
                 refs/sdlc/sync/<agent>; inside the sandbox the clone fetches it from the read-only host repo
                 (/run/sandbox/source) and checks out the same branch.
  during a run   `sbx exec -i <sandbox> -- claude -p ...` with the prompt on stdin. The agent reports to the board
                 through board.py, which forwards to the board server (SDLC_BOARD_URL, with a per-project token)
                 because the board's database is not reachable from the VM.
  after a run    the host fetches the sandbox's HEAD (remote sandbox-<name>, kept by sbx) and moves the agent's host
                 worktree to it, so QA, merges and the board see the commits as if the agent had worked locally.

Only committed work comes back: the team's agents commit before they submit.

  python .sdlc/bin/sandbox.py status            each teammate's sandbox, and whether sbx is ready
  python .sdlc/bin/sandbox.py rm [agent]        remove the sandboxes (fetch first: their clone goes with them)
"""
from __future__ import annotations

import json
import os
import re
import secrets
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sdlc_core import find_root, load_config  # noqa: E402

TOKEN = "agent-token"           # .sdlc/state/: lets sandboxed agents call the board server
SOURCE = "/run/sandbox/source"  # where a clone-mode sandbox sees the host repository, read-only
HOST = "host.docker.internal"   # how a sandbox reaches this machine (its proxy turns it into localhost here)
CACHE = "sandboxes.json"        # .sdlc/state/: each sandbox's clone folder, found once


def enabled(cfg: dict) -> bool:
    return (cfg.get("team") or {}).get("mode") == "sandbox"


def sandboxed(cfg: dict, role: str) -> bool:
    """Roles that run in a sandbox (team.sandbox.roles). The others (the read-only helper, the designer with its
    host-side design plugins) run here as in local mode."""
    return enabled(cfg) and role in ((cfg["team"].get("sandbox") or {}).get("roles") or [])


def ports(cfg: dict) -> list[int]:
    """Ports on this machine that sandboxed agents call: the board's agent port (not the board: its approvals are for
    people), the QA apps the lead starts, the design preview."""
    t = cfg["team"]
    qa = [t["qa"]["port_base"] + i for i in range(max(int(t.get("qa_agents") or 0), 1))]
    return [agent_port(cfg), *qa, (t.get("design") or {}).get("design_port", 8690)]


def for_sandbox(text: str) -> str:
    """Addresses of services on this machine, as a sandbox must write them."""
    return text.replace("http://127.0.0.1:", f"http://{HOST}:").replace("http://localhost:", f"http://{HOST}:")


def sbx_bin() -> str | None:
    return shutil.which("sbx")


def run(*args: str, input: str | None = None, timeout: int = 120) -> subprocess.CompletedProcess:
    return subprocess.run([sbx_bin() or "sbx", *args], input=input, capture_output=True, text=True, timeout=timeout)


def slug(root: Path) -> str:
    return re.sub(r"[^a-z0-9]+", "-", root.name.lower()).strip("-")[:30] or "project"


def name(root: Path, agent: str) -> str:
    return f"sdlc-{slug(root)}-{agent}"


def token(root: Path) -> str:
    p = root / ".sdlc" / "state" / TOKEN
    if not p.exists():
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(secrets.token_hex(24), encoding="utf-8")
        try:
            os.chmod(p, 0o600)
        except OSError:
            pass
    return p.read_text(encoding="utf-8").strip()


def agent_port(cfg: dict) -> int:
    return int((cfg["team"].get("sandbox") or {}).get("agent_port") or 8766)


def board_url(cfg: dict) -> str:
    """Where board.py in a sandbox sends its commands: the board server's agent port, never the board itself."""
    return f"http://{HOST}:{agent_port(cfg)}"


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)


def listing() -> list[dict]:
    r = run("ls", "--json", timeout=30)
    if r.returncode:
        return []
    try:
        d = json.loads(r.stdout or "[]")
    except json.JSONDecodeError:
        return []
    rows = d if isinstance(d, list) else d.get("sandboxes") or []
    return [x for x in rows if isinstance(x, dict)]


def exists(root: Path, agent: str) -> bool:
    return any(x.get("name") == name(root, agent) for x in listing())


def ensure(root: Path, cfg: dict, agent: str) -> str | None:
    """Create the agent's clone-mode sandbox if it is missing, and let sandboxes reach the board and the QA apps on
    this machine (host.docker.internal:<port> arrives here as localhost:<port>). None = ready."""
    if not sbx_bin():
        return "Docker Sandboxes (sbx) is not installed; set team.mode: local in sdlc.yaml or install it"
    if not exists(root, agent):
        r = run("create", "--clone", "--name", name(root, agent), "claude", str(root), timeout=600)
        if r.returncode:
            return f"sbx create {name(root, agent)} failed: {(r.stderr or r.stdout).strip()[-300:]}"
    pol = run("policy", "ls", timeout=30).stdout or ""
    for p in ports(cfg):
        target = f"localhost:{p}"
        if target in pol:
            continue
        r = run("policy", "allow", "network", target, timeout=30)
        if r.returncode:
            return (f"sandboxes cannot be allowed to reach {target}: {(r.stderr or r.stdout).strip()[-200:]}. "
                    "A new Docker Sandboxes install needs a base policy once: sbx policy init balanced")
    return None


def _cache(root: Path) -> Path:
    return root / ".sdlc" / "state" / CACHE


def workdir(root: Path, cfg: dict, agent: str) -> str:
    """The clone's folder inside the sandbox: team.sandbox.workdir when set, else found once and remembered."""
    fixed = (cfg["team"].get("sandbox") or {}).get("workdir") or ""
    if fixed:
        return fixed
    n = name(root, agent)
    try:
        known = json.loads(_cache(root).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        known = {}
    if known.get(n):
        return known[n]
    probe = ('for d in "$PWD" ' + shlex.quote(str(root)) + ' "$HOME/workspace" /workspace; do '
             'git -C "$d" rev-parse --show-toplevel 2>/dev/null && exit 0; done; exit 1')
    r = subprocess.run([sbx_bin() or "sbx", "exec", n, "--", "sh", "-c", probe], capture_output=True, text=True,
                       timeout=60)
    found = (r.stdout or "").strip().splitlines()
    if r.returncode or not found:
        return ""
    known[n] = found[0]
    _cache(root).parent.mkdir(parents=True, exist_ok=True)
    _cache(root).write_text(json.dumps(known, indent=2), encoding="utf-8")
    return found[0]


def env_file(root: Path, agent: str, env: dict) -> Path:
    """Agent variables (some are tracker tokens) go in a private file, not on a command line others can list."""
    p = root / ".sdlc" / "state" / f"sandbox-env-{agent}"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("".join(f"{k}={v}\n" for k, v in env.items()), encoding="utf-8")
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass
    return p


def exec_cmd(root: Path, agent: str, argv: list[str], env: Path | None = None, interactive: bool = False,
             wd: str = "") -> list[str]:
    return [sbx_bin() or "sbx", "exec", *(["-i"] if interactive else []), *(["-w", wd] if wd else []),
            *(["--env-file", str(env)] if env else []), name(root, agent), "--", *argv]


def sync_in(root: Path, agent: str, wt: Path, wd: str) -> str | None:
    """Put the agent's host worktree state (branch and commit) into its sandbox clone. None = done."""
    sha = _git(wt, "rev-parse", "HEAD").stdout.strip()
    branch = _git(wt, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    if not sha:
        return f"{agent}: its worktree has no commit"
    ref = f"refs/sdlc/sync/{agent}"
    r = _git(root, "update-ref", ref, sha)
    if r.returncode:
        return f"{agent}: could not publish its branch to the sandbox: {r.stderr.strip()[:200]}"
    co = f"git checkout -q -f --detach {sha}" if branch in ("", "HEAD") else \
        f"git checkout -q -f -B {shlex.quote(branch)} {sha}"
    script = (f"git fetch -q {SOURCE} +{ref}:refs/remotes/host/{agent} && {co} && git clean -qfd")
    r = subprocess.run(exec_cmd(root, agent, ["sh", "-c", script], wd=wd), capture_output=True, text=True, timeout=300)
    if r.returncode:
        return f"{agent}: syncing its sandbox failed: {(r.stderr or r.stdout).strip()[-300:]}"
    # the lead's current helper scripts, as fresh_bin gives a local worktree (they may be newer than the branch)
    if (wt / ".sdlc" / "bin").is_dir():
        tar = subprocess.run(["tar", "-cf", "-", "-C", str(wt), ".sdlc/bin"], capture_output=True, timeout=60)
        r = subprocess.run(exec_cmd(root, agent, ["tar", "-xf", "-"], interactive=True, wd=wd), input=tar.stdout,
                           capture_output=True, timeout=120)
        if r.returncode:
            return f"{agent}: copying the kit scripts into its sandbox failed: {r.stderr.decode(errors='replace')[-200:]}"
    return None


def sync_out(root: Path, agent: str, wt: Path, wd: str) -> str | None:
    """Bring the sandbox's committed work back into the agent's host worktree. None = done."""
    remote = f"sandbox-{name(root, agent)}"
    ref = f"refs/sdlc/sandbox/{agent}"
    r = _git(root, "fetch", "-q", remote, f"+HEAD:{ref}")
    if r.returncode:
        return f"{agent}: fetching its work from the sandbox failed: {r.stderr.strip()[:300]}"
    b = subprocess.run(exec_cmd(root, agent, ["git", "rev-parse", "--abbrev-ref", "HEAD"], wd=wd),
                       capture_output=True, text=True, timeout=60)
    branch = (b.stdout or "").strip()
    r = _git(wt, "checkout", "-q", "-f", "--detach", ref) if branch in ("", "HEAD") or b.returncode else \
        _git(wt, "checkout", "-q", "-f", "-B", branch, ref)
    if r.returncode:
        return f"{agent}: could not move its worktree to the sandbox's work: {r.stderr.strip()[:300]}"
    return None


def stop_agent(root: Path, agent: str) -> None:
    """Ending `sbx exec` here may leave the agent running in its VM; end it there too."""
    try:
        subprocess.run([sbx_bin() or "sbx", "exec", name(root, agent), "--", "sh", "-c", "pkill -f 'claude -p' || true"],
                       capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        pass


def claude_argv(cmd: list[str], mcp: dict | None) -> list[str]:
    """The local `claude -p ...` command, rewritten for inside a sandbox: no permission prompts (the VM is the
    boundary), MCP servers inline (host files are not visible), no host-only folders or browser paths."""
    out, i = ["claude"], cmd.index("-p") if "-p" in cmd else 1
    while i < len(cmd):
        a = cmd[i]
        if a in ("--mcp-config", "--add-dir", "--plugin-dir"):
            i += 2
            continue
        if a == "--permission-mode":
            out += ["--permission-mode", "bypassPermissions"]
            i += 2
            continue
        out.append(a)
        i += 1
    if mcp:
        mcp = json.loads(json.dumps(mcp))
        pw = (mcp.get("playwright") or {}).get("args") or []
        if "--executable-path" in pw:  # a browser path on this machine means nothing in the VM
            j = pw.index("--executable-path")
            del pw[j:j + 2]
        out += ["--mcp-config", json.dumps({"mcpServers": mcp})]
    return out


APPROVAL = re.compile(r"\b(network:[A-Za-z0-9_\-]+)")


def approvals() -> list[dict]:
    """Requests a sandbox made to a site its policy blocks, waiting for Allow or Dismiss (sbx policy approval ls)."""
    if not sbx_bin():
        return []
    try:
        r = run("policy", "approval", "ls", timeout=20)
    except (OSError, subprocess.SubprocessError):
        return []
    out = []
    for line in (r.stdout or "").splitlines():
        m = APPROVAL.search(line)
        if m:
            what = re.split(r"\ballow \(", line.replace(m.group(1), " "), maxsplit=1)[0]  # drop the option list
            what = " ".join(what.split())
            out.append({"id": m.group(1), "text": what[:200]})
    return out


def respond(req: str, option: str) -> str | None:
    if option not in ("allow", "dismiss") or not APPROVAL.fullmatch(req):
        return "unknown request or option"
    r = run("policy", "approval", "respond", req, "--option", option, timeout=30)
    return None if not r.returncode else (r.stderr or r.stdout).strip()[-200:]


def main() -> None:
    import argparse
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    r = sub.add_parser("rm"); r.add_argument("agent", nargs="?")
    a = ap.parse_args()
    root = find_root()
    if not root:
        sys.exit("not an initialised project (no .sdlc/config.json)")
    cfg = load_config(root)
    if a.cmd == "status":
        print(f"team.mode: {cfg['team'].get('mode', 'local')}")
    if not sbx_bin():
        sys.exit("Docker Sandboxes (sbx) is not installed: https://docs.docker.com/ai/sandboxes/ "
                 "(then: sbx login, sbx policy init balanced) — or set team.mode: local in sdlc.yaml")
    mine = [x for x in listing() if str(x.get("name", "")).startswith(f"sdlc-{slug(root)}-")]
    if a.cmd == "status":
        for x in mine:
            print(f"  {x.get('name')}: {x.get('status') or x.get('state') or '?'}")
        if not mine:
            print("  no teammate sandboxes yet (they are created when the team starts)")
        return
    for x in mine:
        if a.agent and x.get("name") != name(root, a.agent):
            continue
        r = run("rm", "-f", x["name"], timeout=120)
        print(f"removed {x['name']}" if not r.returncode else f"{x['name']}: {(r.stderr or r.stdout).strip()}")


if __name__ == "__main__":
    main()
