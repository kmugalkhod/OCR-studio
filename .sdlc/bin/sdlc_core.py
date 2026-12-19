"""Shared helpers for the AI-Native SDLC kit: config, glob matching, audit log, change discovery.

Used by the plugin hooks and by the repo-local CLI in .sdlc/bin/. Standard library only.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys

# Windows consoles default to cp1252, which cannot print the arrows and dashes these tools use
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
from datetime import datetime, timezone
from pathlib import Path

CONFIG_REL = ".sdlc/config.json"

DEFAULTS: dict = {
    "changes_dir": "sdlc/changes",
    "lessons_dir": "sdlc/lessons",
    "protected_paths": [],
    "test_globs": [
        "tests/**", "test/**", "**/__tests__/**",
        "**/test_*.py", "**/*_test.py", "**/*_test.go",
        "**/*.test.*", "**/*.spec.*", "**/src/test/**", "**/itest/**",
    ],
    "verify": {"setup": "", "build": "", "test": "", "lint": ""},
    "format_cmd": "",
    "lint_on_edit_cmd": "",
    "prod_gate": {
        "patterns": [r"\bdeploy\b.*\bprod(uction)?\b", r"\bhelm\b.*\b(upgrade|install)\b.*\bprod", r"\bkubectl\b.*\b(apply|delete|rollout)\b.*\bprod"],
        "approval_env": "RELEASE_APPROVAL",
        "approval_ttl_minutes": 120,
    },
    "protected_branches": ["main", "master"],
    "secret_scan": True,
    "secret_scan_exclude": [],
    "tracker": {"type": "internal", "url_template": "",
                "jira": {"base_url": "", "project_key": ""}, "linear": {"team_key": ""}},
    "vcs": "auto",
    "model_choices": ["haiku", "sonnet", "opus"],  # what the board's model picker offers
    "gates": {"wait_minutes": 110},  # how long one `gate.py ask` waits before returning "timeout" (then ask again)
    "models": {
        "spec": "sonnet", "plan": "sonnet", "build": "sonnet",
        "review": "sonnet", "gate": "sonnet", "triage": "sonnet", "evals": "sonnet",
    },
    "pipeline": {"commit": True, "branch_prefix": "sdlc/", "open_pr": False, "max_fix_rounds": 3,
                 "allowed_bash": [], "merge_mode": "trial"},
    "evals": {"dir": "evals/cases", "threshold": 0.9},
    "holdout": {"enabled": True, "start_cmd": "", "port": 8650},
    "checks": {"deep_globs": [], "mutation_timeout": 600},
    "team": {
        "developers": 2, "qa_agents": 1,
        "mode": "local",  # local: each agent in a git worktree here · sandbox: each in its own Docker Sandbox (VM)
        # sandbox mode: which roles get a sandbox (the others run here), and the clone's folder inside it ("" = find it)
        # agent_port: the one port sandboxed agents may call here (board.py commands); the board's own port stays closed
        "sandbox": {"roles": ["developer", "qa"], "workdir": "", "agent_port": 8766},
        "models": {"planner": "sonnet", "developer": "sonnet", "qa": "sonnet", "helper": "sonnet",
                   "designer": "sonnet", "architect": "opus"},
        "architect": {"mode": "auto", "timeout_minutes": 30},  # auto: before the first plan of a change | off
        "max_qa_rounds": 3, "max_dev_attempts": 2, "max_help_rounds": 2, "run_timeout_minutes": 40,
        "stall_minutes": 12, "plan_max_files": 10, "supervisor": {"mode": "trial", "model": ""},
        "branch_prefix": "team/", "worktree_dir": ".sdlc/worktrees",
        "allowed_bash": [],
        "qa": {"start_cmd": "", "health_path": "/", "port_base": 8600, "start_timeout": 60,
               "browser": "playwright-mcp", "browser_executable": "", "browser_args": [],
               "minutes_per_task": 4},
        "design": {"mode": "auto", "approval": "human", "max_rounds": 3, "approval_timeout_minutes": 240,
                   "plugin_dirs": [], "design_port": 8690,
                   "ui_globs": ["**/*.html", "**/*.css", "**/*.scss", "**/*.jsx", "**/*.tsx", "**/*.vue",
                                "**/*.svelte", "**/static/**", "**/templates/**", "**/components/**",
                                "**/pages/**", "**/app/**/page.*", "**/ui/**"]},
        "poll_seconds": 3, "sync_seconds": 10, "board_port": 8765,
    },
}


def utcnow() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def find_root(start: str | os.PathLike | None = None) -> Path | None:
    """Walk up from start (or cwd) to the first directory holding .sdlc/config.json."""
    p = Path(start or os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()).resolve()
    for d in [p, *p.parents]:
        if (d / CONFIG_REL).is_file():
            return d
    return None


def _merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in over.items():
        out[k] = _merge(base[k], v) if isinstance(v, dict) and isinstance(base.get(k), dict) else v
    return out


def _base_config(root: Path) -> dict:
    """Kit defaults + .sdlc/config.json (the team's committed baseline)."""
    try:
        user = json.loads((root / CONFIG_REL).read_text(encoding="utf-8"))
    except Exception as e:  # broken config must not silently disable gates
        print(f"sdlc: cannot parse {CONFIG_REL}: {e}; using defaults", file=sys.stderr)
        user = {}
    return _merge(json.loads(json.dumps(DEFAULTS)), user)  # a copy: overrides must not leak into DEFAULTS


def load_config(root: Path) -> dict:
    """Effective config: defaults < .sdlc/config.json < older board picks (controls.json) < sdlc.yaml."""
    cfg = _base_config(root)
    for phase, model in (read_controls(root).get("models") or {}).items():
        for key in PHASE_KEYS.get(phase, []):
            if model:
                _set(cfg, key, model)
    for key, value in settings_overrides(read_settings(root)).items():
        _set(cfg, key, value)
    return cfg


# ---------------------------------------------------------------- sdlc.yaml: the one settings file a person edits
SETTINGS_REL = "sdlc.yaml"
# sdlc.yaml path -> config keys it drives. "models.<phase>" are added from PHASES below.
SETTINGS_KEYS = {
    "team.developers": ["team.developers"],
    "team.qa_agents": ["team.qa_agents"],
    "team.mode": ["team.mode"],
    "ports.board": ["team.board_port"],
    "ports.holdout": ["holdout.port"],
    "ports.qa": ["team.qa.port_base"],
    "commands.setup": ["verify.setup"],
    "commands.build": ["verify.build"],
    "commands.test": ["verify.test"],
    "commands.lint": ["verify.lint"],
    "commands.start": ["team.qa.start_cmd", "holdout.start_cmd"],
}
_KEY_RE = re.compile(r"^(?P<ind>\s*)(?P<key>[A-Za-z_][\w-]*):(?:[ \t]+(?P<val>.*?))?\s*$")


def _strip_comment(v: str) -> str:
    """Drop a trailing ' # comment' that is not inside quotes."""
    q = None
    for i, c in enumerate(v):
        if c in "\"'" and (q is None or q == c):
            q = None if q else c
        elif c == "#" and q is None and (i == 0 or v[i - 1] in " \t"):
            return v[:i].rstrip()
    return v.strip()


def _scalar(v: str):
    v = _strip_comment(v)
    if len(v) >= 2 and v[0] == v[-1] == '"':
        try:
            return json.loads(v)
        except Exception:
            return v[1:-1]
    if len(v) >= 2 and v[0] == v[-1] == "'":
        return v[1:-1].replace("''", "'")
    low = v.lower()
    if low in ("true", "yes", "on"):
        return True
    if low in ("false", "no", "off"):
        return False
    if low in ("", "null", "~"):
        return ""
    if re.fullmatch(r"-?\d+", v):
        return int(v)
    return v


def parse_settings(text: str) -> dict:
    """The small YAML subset sdlc.yaml uses: nested `key:` blocks and `key: value` lines, # comments.
    A bare `key:` opens a block only when the next line is indented deeper; otherwise it is an empty value."""
    rows = []
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        m = _KEY_RE.match(line)
        if m:
            rows.append((len(m["ind"].expandtabs(2)), m["key"], m["val"]))
    out: dict = {}
    stack: list[tuple[int, dict]] = [(-1, out)]
    for i, (ind, key, val) in enumerate(rows):
        while ind <= stack[-1][0]:
            stack.pop()
        parent = stack[-1][1]
        bare = val is None or _strip_comment(val) == ""
        if bare and i + 1 < len(rows) and rows[i + 1][0] > ind:
            parent[key] = {}
            stack.append((ind, parent[key]))
        else:
            parent[key] = "" if bare else _scalar(val)
    return out


def read_settings(root: Path) -> dict:
    p = root / SETTINGS_REL
    try:
        return parse_settings(p.read_text(encoding="utf-8")) if p.is_file() else {}
    except Exception as e:
        print(f"sdlc: cannot read {SETTINGS_REL}: {e}; ignoring it", file=sys.stderr)
        return {}


def _flat(d: dict, prefix: str = "") -> dict:
    out = {}
    for k, v in d.items():
        if isinstance(v, dict):
            out.update(_flat(v, f"{prefix}{k}."))
        else:
            out[f"{prefix}{k}"] = v
    return out


def settings_keys() -> dict:
    return {**{f"models.{p}": keys for p, _, keys in PHASES}, **SETTINGS_KEYS}


def settings_overrides(settings: dict) -> dict:
    """sdlc.yaml values as config keys. Empty values mean 'use the default'."""
    keys, out = settings_keys(), {}
    for path, value in _flat(settings).items():
        if path in keys and value not in ("", None):
            for k in keys[path]:
                out[k] = value
    return out


def _fmt(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    v = str(v)
    return json.dumps(v) if (v == "" or re.search(r"[:#{}\[\],&*!|>'\"%@`]|^\s|\s$", v)
                             or v.lower() in ("true", "false", "yes", "no", "on", "off", "null")) else v


def update_settings(root: Path, changes: dict) -> Path:
    """Set `section.key` (or top-level `key`) values in sdlc.yaml in place, keeping comments and layout."""
    p = ensure_settings(root)
    lines = p.read_text(encoding="utf-8").splitlines()
    for path, value in changes.items():
        *sect, key = path.split(".")
        section, start, end, found = sect[0] if sect else "", 0, len(lines), False
        if section:  # the lines of that section: from `section:` to the next top-level key
            idx = next((i for i, l in enumerate(lines) if re.match(rf"^{re.escape(section)}:\s*(#.*)?$", l)), None)
            if idx is None:
                lines += ["", f"{section}:"]
                idx = len(lines) - 1
            start = idx + 1
            end = next((i for i in range(start, len(lines)) if re.match(r"^[A-Za-z_]", lines[i])), len(lines))
        for i in range(start, end):
            m = _KEY_RE.match(lines[i])
            if m and m["key"] == key and (bool(m["ind"]) == bool(section)):
                rest = lines[i][m.end("key") + 1:]
                comment = ""
                cut = _strip_comment(rest)
                if len(rest.strip()) > len(cut):
                    comment = "  " + rest.strip()[len(cut):].strip()
                lines[i] = f"{m['ind']}{key}: {_fmt(value)}{comment}"
                found = True
                break
        if not found:
            lines.insert(end, f"{'  ' if section else ''}{key}: {_fmt(value)}")
    tmp = p.with_suffix(".tmp")
    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.replace(tmp, p)
    return p


SETTINGS_TEMPLATE = """\
# AI-native SDLC settings for this project. This is the only file you need to edit.
# Change it by hand, on the board, or ask Claude in the chat ("set the build model to haiku").
# Changes apply to the next stage or agent that starts. Agents working on their own can't change it.
# This file is yours: it is not committed (see .gitignore). Advanced options: .sdlc/config.json.

# true = no approval stops. Pushing to main and production deploys still always ask a human.
yolo: {yolo}

# With yolo false: gates that approve themselves anyway, comma-separated, from
# intent, spec, architecture, plan, design, review. Empty = every gate waits for you.
auto_approve: {auto}

# Model per phase: {choices}
models:
  spec: {m_spec}  # intent and spec
  architect: {m_architect}  # architecture
  plan: {m_plan}
  design: {m_design}  # screen mockups
  build: {m_build}  # writing the code (developers)
  qa: {m_qa}  # testing in the browser
  review: {m_review}  # reviewers, gates, triage, evals

# Agent team, used by /sdlc:loop --team.
team:
  developers: {developers}
  qa_agents: {qa_agents}
  mode: {mode}  # local = git worktrees on this machine · sandbox = each agent in its own Docker Sandbox

# Ports. Give each copy of a project its own, so several can run side by side.
ports:
  board: {board}  # the board in your browser
  holdout: {holdout}  # hidden-scenario checks
  qa: {qa}  # first port for the QA agents' app servers

# How to set up, build, test, lint and start this project. Empty = not used.
commands:
  setup: {setup}
  build: {build}
  test: {test}
  lint: {lint}
  start: {start}  # starts the app for QA; {{port}} is filled in
"""


def ensure_settings(root: Path) -> Path:
    """Create sdlc.yaml from the current effective settings if it does not exist yet (and keep it out of git).
    Older board picks in .sdlc/state/controls.json move into it."""
    p = root / SETTINGS_REL
    if not p.exists():
        cfg = load_config(root)
        c = read_controls(root)
        v = {"yolo": _fmt(bool(c.get("yolo"))), "auto": '""', "choices": ", ".join(cfg.get("model_choices") or ["haiku", "sonnet", "opus"])}
        for ph, _, keys in PHASES:
            v[f"m_{ph}"] = _fmt(_get(cfg, keys[0]) or "")
        t, q = cfg["team"], cfg["team"]["qa"]
        v.update(developers=t["developers"], qa_agents=t["qa_agents"], mode=t.get("mode") or "local", board=t["board_port"], holdout=cfg["holdout"]["port"],
                 qa=q["port_base"], start=_fmt(q.get("start_cmd") or cfg["holdout"].get("start_cmd") or ""),
                 **{k: _fmt(cfg["verify"].get(k) or "") for k in ("setup", "build", "test", "lint")})
        p.write_text(SETTINGS_TEMPLATE.format(**v), encoding="utf-8")
        if c.get("models") or "yolo" in c:  # one source of truth from now on
            c.pop("models", None); c.pop("yolo", None)
            sp = state_path(root, CONTROLS)
            if sp.exists():
                sp.write_text(json.dumps(c, indent=2), encoding="utf-8")
    gi = root / ".gitignore"
    try:
        have = gi.read_text(encoding="utf-8").splitlines() if gi.exists() else []
        if SETTINGS_REL not in [l.strip().lstrip("/") for l in have]:
            with gi.open("a", encoding="utf-8") as f:
                f.write(("" if not have or have[-1] == "" else "\n") + f"# personal AI-native SDLC settings\n{SETTINGS_REL}\n")
    except OSError:
        pass
    return p


# ---------------------------------------------------------------- run controls (set by the human on the board)
CONTROLS = "controls.json"
# phase on the board -> the config keys it drives (every agent of that phase reads one of these)
PHASES = [
    ("spec", "Intent & spec", ["models.spec"]),
    ("architect", "Architecture", ["team.models.architect"]),
    ("plan", "Plan", ["models.plan", "team.models.planner"]),
    ("design", "Design", ["team.models.designer"]),
    ("build", "Build", ["models.build", "team.models.developer", "team.models.helper"]),
    ("qa", "QA", ["team.models.qa"]),
    ("review", "Review & gates", ["models.review", "models.gate", "models.triage", "models.evals"]),
]
PHASE_KEYS = {p: keys for p, _, keys in PHASES}


def _get(d: dict, dotted: str):
    for k in dotted.split("."):
        d = d.get(k) if isinstance(d, dict) else None
    return d


def _set(d: dict, dotted: str, v) -> None:
    *path, last = dotted.split(".")
    for k in path:
        d = d.setdefault(k, {})
    d[last] = v


def read_controls(root: Path) -> dict:
    return read_state(root, CONTROLS) or {}


def write_controls(root: Path, by: str = "", **changes) -> dict:
    """The board's YOLO switch and model picks go into sdlc.yaml (one source of truth); anything else into
    .sdlc/state/controls.json. Only a person sets these: the board, a terminal, or Claude when asked in the chat."""
    to_yaml = {}
    if "yolo" in changes:
        to_yaml["yolo"] = bool(changes.pop("yolo"))
    for phase, model in (changes.pop("models", None) or {}).items():
        if phase in PHASE_KEYS:
            to_yaml[f"models.{phase}"] = model or _get(_base_config(root), PHASE_KEYS[phase][0]) or ""
    if to_yaml:
        update_settings(root, to_yaml)
        audit(root, "settings", **to_yaml, by=by or os.environ.get("USER") or os.environ.get("USERNAME") or "human")
    c = read_controls(root)
    for k, v in changes.items():
        if k == "models":
            m = dict(c.get("models") or {})
            for phase, model in (v or {}).items():
                if phase in PHASE_KEYS:
                    if model:
                        m[phase] = model
                    else:
                        m.pop(phase, None)
            c["models"] = m
        else:
            c[k] = v
    c["updated_at"], c["updated_by"] = utcnow(), by or os.environ.get("USER") or os.environ.get("USERNAME") or "human"
    p = state_path(root, CONTROLS)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(c, indent=2), encoding="utf-8")
    os.replace(tmp, p)
    audit(root, "controls", **{k: v for k, v in changes.items()}, by=c["updated_by"])
    return {**c, "yolo": yolo(root)}


GATES = ("intent", "spec", "architecture", "plan", "design", "review")  # the gates a person may let pass on their own


def auto_gates(root: Path) -> list[str]:
    """Gates sdlc.yaml's auto_approve lets through without a person (yolo off). Unknown names are ignored."""
    v = read_settings(root).get("auto_approve") or ""
    names = [x.strip().lower() for x in (v if isinstance(v, list) else str(v).split(","))]
    return [g for g in GATES if g in names]


def yolo(root: Path, gate: str | None = None) -> bool:
    """YOLO: the person switched approvals off for this project, or (with `gate`) for that one gate through
    auto_approve. Never covers pushes to main or production deploys."""
    s = read_settings(root)
    on = bool(s["yolo"]) if "yolo" in s else bool(read_controls(root).get("yolo"))
    return on or bool(gate and gate.split(":")[0] in auto_gates(root))


def phase_models(root: Path, cfg: dict | None = None) -> list[dict]:
    """Each phase with the model it runs on now, its config default, and whether the board overrides it."""
    cfg = cfg or load_config(root)
    base = _base_config(root)
    over = {**(read_controls(root).get("models") or {}), **(read_settings(root).get("models") or {})}
    over = {p: m for p, m in over.items() if m and m != _get(base, PHASE_KEYS.get(p, [""])[0])}
    return [{"phase": p, "label": label, "model": _get(cfg, keys[0]) or "", "default": _get(base, keys[0]) or "",
             "override": over.get(p, "")} for p, label, keys in PHASES]


def glob_to_regex(pattern: str) -> re.Pattern:
    """Gitignore-ish glob: ** spans directories, * and ? stay within a segment."""
    i, out = 0, ""
    while i < len(pattern):
        c = pattern[i]
        if pattern.startswith("**/", i):
            out += "(?:.*/)?"; i += 3; continue
        if pattern.startswith("**", i):
            out += ".*"; i += 2; continue
        out += {"*": "[^/]*", "?": "[^/]"}.get(c, re.escape(c)); i += 1
    return re.compile("^" + out + "$")


def matches_any(rel_path: str, patterns: list[str]) -> str | None:
    rel = rel_path.replace("\\", "/")
    while rel.startswith("./"):
        rel = rel[2:]
    for pat in patterns or []:
        if glob_to_regex(pat).match(rel):
            return pat
    return None


def rel_to_root(root: Path, path: str) -> str:
    p = Path(path)
    if not p.is_absolute():
        p = root / p
    try:
        return p.resolve().relative_to(root).as_posix()
    except ValueError:
        return p.as_posix()  # outside the repo


def audit(root: Path, event: str, **fields) -> None:
    """Append one JSON line to .sdlc/audit.jsonl (who/what/when for gate decisions)."""
    try:
        line = {"ts": utcnow(), "event": event, "user": os.environ.get("USER") or os.environ.get("USERNAME"), **fields}
        with open(root / ".sdlc" / "audit.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(line) + "\n")
    except Exception:
        pass


def state_path(root: Path, name: str) -> Path:
    return root / ".sdlc" / "state" / name


def read_state(root: Path, name: str) -> dict | None:
    p = state_path(root, name)
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None
    except Exception:
        return None


def git(root: Path, *args: str) -> str:
    try:
        return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30).stdout.strip()
    except Exception:
        return ""


def changes(root: Path, cfg: dict) -> list[Path]:
    d = root / cfg["changes_dir"]
    return sorted([p for p in d.iterdir() if p.is_dir()]) if d.is_dir() else []


def architecture_problem(root: Path) -> str | None:
    """None when there is no sdlc/ARCHITECTURE.md or a human approved it; else why planning must wait."""
    f = root / "sdlc" / "ARCHITECTURE.md"
    status = header_field(f, "Status")
    if status is None or status in ("approved", "accepted"):
        return None
    return (f"sdlc/ARCHITECTURE.md is Status: {status} — a human approves the architecture before it is planned "
            "against (run /sdlc:architect or /sdlc:loop)")


def header_field(md_path: Path, field: str) -> str | None:
    """Read 'Field: value' from the first 15 lines of an artifact (e.g. Status: accepted)."""
    if not md_path.is_file():
        return None
    for line in md_path.read_text(encoding="utf-8", errors="ignore").splitlines()[:15]:
        m = re.search(rf"\b{re.escape(field)}:\s*[*`]*([A-Za-z0-9][\w-]*)", line, re.I)
        if m:
            return m.group(1).lower()
    return None


def stage_of(change_dir: Path) -> str:
    """Infer where a change sits in the loop from which artifacts exist and their Status lines."""
    i, s, p = (change_dir / f for f in ("intent.md", "spec.md", "plan.md"))
    if (change_dir / "review.md").is_file():
        return "review"
    if p.is_file():
        st = header_field(p, "Status") or "draft"
        return "build" if st in ("accepted", "approved", "in-progress", "implemented") else "plan"
    if s.is_file():
        st = header_field(s, "Status") or "draft"
        return "plan-ready" if st in ("accepted", "approved") else "design"
    if i.is_file():
        st = header_field(i, "Status") or "draft"
        if st == "rejected":
            return "rejected"
        return "design-ready" if st in ("accepted", "approved") else "intent"
    return "empty"


MANIFESTS = ("requirements.txt", "requirements-dev.txt", "pyproject.toml", "setup.cfg", "setup.py", "Pipfile.lock",
             "poetry.lock", "uv.lock", "package.json", "package-lock.json", "pnpm-lock.yaml", "yarn.lock")


def setup_signature(root: Path, cmd: str) -> str:
    """Hash of every dependency manifest plus whether the installed envs exist. Empty when nothing to compare."""
    h, seen = hashlib.sha1(cmd.encode()), 0
    for dirpath, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in (".git", ".venv", "venv", "node_modules", ".sdlc", "dist", "build",
                                                "__pycache__", ".pytest_cache")]
        if len(Path(dirpath).relative_to(root).parts) > 3:
            dirs[:] = []
            continue
        for f in sorted(files):
            if f in MANIFESTS:
                fp = Path(dirpath) / f
                h.update(fp.relative_to(root).as_posix().encode())
                h.update(fp.read_bytes())
                seen += 1
                if f == "package.json":
                    h.update(b"nm" if (Path(dirpath) / "node_modules").is_dir() else b"no-nm")
    for venv in (".venv", "venv"):
        if venv in cmd:
            h.update(b"venv" if (root / venv).is_dir() else b"no-venv")
    return h.hexdigest() if seen else ""


_NPM_PREFIX_INSTALL = re.compile(
    r"npm\s+(?:--prefix[ =]|-C\s+)([^\s&|;]+)\s+((?:install|i|ci)\b[^&|;]*)"     # npm --prefix DIR install ...
    r"|npm\s+((?:install|i|ci)\b[^&|;]*?)\s+--prefix[ =]([^\s&|;]+)([^&|;]*)")       # npm install ... --prefix DIR


def portable_cmd(cmd: str) -> str:
    """Make a configured command work on this OS without the user editing config.
    - `npm --prefix DIR install` is unreliable (on Windows npm looks for package.json in the current folder):
      run it inside DIR instead, with pushd/popd so later commands still start from the repo root (bash and cmd).
    - Windows virtualenvs keep executables in .venv\\Scripts, not .venv/bin."""
    def fix(m: re.Match) -> str:
        if m.group(1):
            d, rest = m.group(1), m.group(2).strip()
        else:
            d, rest = m.group(4), (m.group(3) + (m.group(5) or "")).strip()
        tail = " " if m.group(0)[-1:].isspace() else ""
        if os.name == "nt":  # cmd.exe has no subshell; pushd/popd puts later commands back at the repo root
            return f"pushd {d} && npm {rest} && popd{tail}"
        return f"(cd {d} && npm {rest}){tail}"
    cmd = _NPM_PREFIX_INSTALL.sub(fix, cmd)
    if os.name == "nt":
        cmd = re.sub(r"(\.?venv)/bin/", r"\1\\Scripts\\", cmd)
    return cmd
