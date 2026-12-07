# ORCH-concise.md — a short working agreement for Claude Code (v2.1)

**One file. Drop it in a repo root. It installs itself.**

The lean alternative to `ORCH.md`: one session (Opus or Sonnet) does the work itself, under a
short `CLAUDE.md` block. Two small scripts enforce what matters most. A PreToolUse **guard** stops
destructive commands, and a git **commit gate** stops red, skipped or deleted tests. Claude Code's
permission rules back the guard up. There is no subagent fleet, no packets and no memory plane.

What it keeps from ORCH, because each earned its place there and costs little here:

| ORCH idea | here |
|---|---|
| guards are code, not prose | `concise_guard.py` parses each command, and the `deny`/`ask` rules in `.claude/settings.json` back it up |
| the repo's own gates, at base and at head | `.claude/checks` lists every check; `concise_checks.py run` runs them, and the commit gate enforces them |
| tests are evidence, not decoration | the gate refuses deleted, skipped or weakened tests and dropped checks, and asks for a test with every code change |
| a number counts only if tracked code reproduces it | one rule |
| a gain on the set you tuned on is not evidence | one rule: keep a held-out set |
| don't agree by default; confidence words; brief | the answering rules, verbatim in spirit |

What it drops: orchestrator/executor split, task packets and their lint, worktree per task,
review panel and votes, memory blocks, registry, traces, fitness, loop modes. If a comparison
shows one of those paying for itself, add that one back — not the whole system.

New in v2 (v1 had only the CLAUDE.md block and a short settings fragment):
- **The guard** (`.claude/hooks/concise_guard.py`). It parses compound commands, `sh -c`,
  `$(...)`, `sudo`/`env`/`xargs` wrappers, git aliases and flags in any order. It denies force
  pushes, `reset --hard`, `clean -f`, `branch -D`, `stash clear`, history rewrites,
  `rm -r` of `/`, `~`, the repo or `.git`, disk tools, and every way of skipping the commit gate.
  It asks about pushes, rebases, amends, discarding uncommitted work, any other recursive `rm`,
  deleting tests, publishing, migrations and destructive SQL, cloud or infrastructure deletes, and
  `sudo`. It never allows anything on its own.
- **The checks list** (`.claude/checks`). It holds every test suite and script in two tiers:
  `commit` runs unattended, `live` needs hardware, a desktop, network or secrets. The installer
  discovers it from make, just, task, npm/pnpm/yarn/bun, cargo, go, pytest, CMake, meson,
  gradle, maven, dotnet, mix, rspec, deno, composer, loose `tests/` scripts and CI workflows.
  After that, Claude keeps it current.
- **The commit gate** (git `commit-msg` hook). It refuses a commit when:
  - a `commit` check fails, or passes but reports skipped tests;
  - unstaged changes mean the checks would test something other than the commit;
  - a test file is deleted, tests or asserts get fewer, or skip/only/xfail markers are added;
  - a build file stops mentioning a test, or narrows which tests run;
  - a check is removed, changed, masked with `|| true` or moved to `live`;
  - a new test script isn't run by any check;
  - code changes without a test change and without a `No-test: <why>` line.

  Only the user overrides it, with `git commit --no-verify` in their own terminal; the guard denies
  that to Claude. The gate applies to the user's own commits too.

New in v2.1: a short **Code that lasts** block, aimed at the ways AI-written code wears a codebase
down: duplicated helpers, speculative layers, leaky modules, leftover code, swallowed errors and
narrating comments. Its "deep modules, narrow interfaces" rule follows Ousterhout's *A Philosophy
of Software Design*, the idea behind the `deslop-please` linter. For Rust, that linter can be added
as a `commit` line in `.claude/checks`, with an allow file so only new findings block a commit.

## 0. Install

Run from the repo root. Safe to re-run (it is also the update, including from v1). Writes only
inside the repo and its `.git/`. Needs `python3` (3.8+) and `git`.

```bash
python3 - ORCH-concise.md <<'INSTALL'
import json, os, pathlib, re, subprocess, sys

args = sys.argv[2:]
check, uninstall, force = "--check" in args, "--uninstall" in args, "--force" in args
git_mode = args[args.index("--git") + 1] if "--git" in args[:-1] else "ignored"
assert git_mode in ("ignored", "tracked"), "--git takes ignored or tracked"

src = pathlib.Path(sys.argv[1]).read_text()
files = dict(re.findall(r"^````\nFILE: (\S+)[^\n]*\n```\w*\n(.*?)\n```\n````$", src, re.S | re.M))
OURS = ["CLAUDE.md", ".claude/settings.json", ".claude/hooks/concise_guard.py", ".claude/hooks/concise_checks.py"]
assert set(files) == set(OURS), f"unexpected FILE blocks: {sorted(files)}"

def git(*a, cwd=None):
    r = subprocess.run(["git", *a], capture_output=True, text=True, cwd=cwd)
    return r.stdout.strip() if r.returncode == 0 else None

root = pathlib.Path(git("rev-parse", "--show-toplevel") or ".").resolve()
in_git = git("rev-parse", "--git-dir", cwd=root) is not None
changed, notes = [], []

def put(rel, text, mode=None):
    """Write text to root/rel if it differs; None removes the file."""
    p = root / rel
    cur = p.read_text() if p.exists() else None
    if cur == text:
        return
    changed.append(rel)
    if check:
        return
    if text is None:
        p.unlink()
    else:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        if mode:
            p.chmod(mode)

# ── CLAUDE.md: our marked block, appended or replaced in place
BEGIN, END = "<!-- ORCH-concise", "<!-- /ORCH-concise -->"
BLOCK_RE = re.compile(re.escape(BEGIN) + r".*?" + re.escape(END) + r"\n?", re.S)
claude_md = root / "CLAUDE.md"
current = claude_md.read_text() if claude_md.exists() else ""
if "<!-- ORCH v" in current and not uninstall and not force:
    sys.exit("full ORCH is installed in CLAUDE.md; remove it first (or --force to keep both, which defeats a comparison)")
stripped = BLOCK_RE.sub("", current)
new_md = stripped if uninstall else (stripped.rstrip() + "\n\n" if stripped.strip() else "") + files["CLAUDE.md"] + "\n"
put("CLAUDE.md", None if uninstall and not new_md.strip() else new_md)

# ── .claude/settings.json: merge our rules and our hook; never replace the user's
V1_RULES = ["Bash(git push --force:*)", "Bash(git push -f:*)", "Bash(git push --force-with-lease:*)",
            "Bash(git reset --hard:*)", "Bash(git clean -f:*)", "Bash(git clean -fd:*)", "Bash(git clean -fdx:*)",
            "Bash(git branch -D:*)", "Bash(rm -rf /:*)", "Bash(rm -rf ~:*)", "Bash(git push:*)",
            "Bash(git rebase:*)", "Bash(git filter-branch:*)", "Bash(rm -rf:*)"]
ours = json.loads(files[".claude/settings.json"])
sp = root / ".claude/settings.json"
settings = json.loads(sp.read_text()) if sp.exists() else {}
perms = settings.setdefault("permissions", {})
for kind in ("deny", "ask", "allow"):
    rules = ours["permissions"].get(kind, [])
    have = [r for r in perms.get(kind, []) if r not in rules and r not in V1_RULES]
    perms[kind] = have if uninstall else have + rules
    if not perms[kind]:
        del perms[kind]
if not perms:
    del settings["permissions"]
is_ours = lambda entry: "concise_guard.py" in json.dumps(entry)
hooks = settings.setdefault("hooks", {})
pre = [e for e in hooks.get("PreToolUse", []) if not is_ours(e)]
hooks["PreToolUse"] = pre if uninstall else pre + ours["hooks"]["PreToolUse"]
if not hooks["PreToolUse"]:
    del hooks["PreToolUse"]
if not hooks:
    del settings["hooks"]
if "orch-guard.py" in json.dumps(settings.get("hooks", {})):
    notes.append("warning: .claude/settings.json still wires ORCH's orch-guard.py; this is not a clean concise install")
put(".claude/settings.json", None if uninstall and not settings else json.dumps(settings, indent=2) + "\n")

# ── the guard and the gate scripts
for rel in OURS[2:]:
    put(rel, None if uninstall and (root / rel).exists() else (None if uninstall else files[rel] + "\n"), 0o755)

# ── git's commit-msg hook: runs the gate. A hook that was there first is kept as commit-msg.local
SHIM = """#!/bin/sh
# ORCH-concise commit gate (written by ORCH-concise.md). Bypass, user only: git commit --no-verify
if [ -x "$0.local" ]; then "$0.local" "$@" || exit $?; fi
root=$(git rev-parse --show-toplevel) || exit 1
gate="$root/.claude/hooks/concise_checks.py"
[ -f "$gate" ] || gate="$(git rev-parse --path-format=absolute --git-common-dir)/../.claude/hooks/concise_checks.py"
command -v python3 >/dev/null 2>&1 || { echo "commit gate: python3 not found, so the commit is refused" >&2; exit 1; }
exec python3 "$gate" gate "$@"
"""
if in_git:
    custom = git("config", "core.hooksPath", cwd=root)
    hooks_dir = pathlib.Path(git("rev-parse", "--path-format=absolute", "--git-path", "hooks", cwd=root))
    hook = hooks_dir / "commit-msg"
    if custom and not uninstall:
        notes.append(f"warning: core.hooksPath={custom} (husky or similar), so git ignores .git/hooks. Add this "
                     f"line to {custom}/commit-msg yourself:\n  python3 \"$(git rev-parse --show-toplevel)"
                     "/.claude/hooks/concise_checks.py\" gate \"$1\" || exit 1")
    else:
        mine = hook.exists() and "ORCH-concise commit gate" in hook.read_text(errors="replace")
        local = hooks_dir / "commit-msg.local"
        if uninstall:
            if mine:
                changed.append(str(hook))
                if not check:
                    hook.unlink()
                    if local.exists():
                        local.rename(hook)
        elif not mine or hook.read_text() != SHIM:
            changed.append(str(hook))
            if not check:
                hooks_dir.mkdir(parents=True, exist_ok=True)
                if hook.exists() and not mine:
                    if local.exists():
                        sys.exit(f"{hook} and {local} both exist; merge them by hand, then re-run")
                    hook.rename(local)
                    notes.append(f"your existing commit-msg hook now runs first, as {local.name}")
                hook.write_text(SHIM)
                hook.chmod(0o755)

# ── .claude/checks: the repo's checks, discovered once; afterwards it is the user's and Claude's
manifest = root / ".claude/checks"
if not uninstall and not manifest.exists():
    changed.append(".claude/checks")
    if not check:
        subprocess.run([sys.executable, str(root / ".claude/hooks/concise_checks.py"), "discover", "--write"],
                       cwd=root, check=True)
        notes.append("wrote .claude/checks from what the repo declares; review it (Claude does on its first task)")
elif uninstall and manifest.exists():
    notes.append(".claude/checks kept (it is your data); delete it by hand if unwanted")

# ── git visibility: ignored (default) hides our files via .git/info/exclude; tracked leaves them to you
if in_git:
    exclude = pathlib.Path(git("rev-parse", "--path-format=absolute", "--git-path", "info/exclude", cwd=root))
    EX_BEGIN, EX_END = "# >>> ORCH-concise >>>", "# <<< ORCH-concise <<<"
    ex_text = exclude.read_text() if exclude.exists() else ""
    ex_new = re.sub(re.escape(EX_BEGIN) + r".*?" + re.escape(EX_END) + r"\n?", "", ex_text, flags=re.S)
    mine = OURS + [".claude/checks"]
    untracked = [p for p in mine if not git("ls-files", "--error-unmatch", p, cwd=root)]
    if git_mode == "ignored" and not uninstall and untracked:
        ex_new = ex_new.rstrip("\n") + "\n" + EX_BEGIN + "\n" + "\n".join("/" + p for p in untracked) + "\n" + EX_END + "\n"
    if git_mode == "ignored" and not uninstall and set(mine) - set(untracked):
        notes.append("already tracked by git, left visible: " + ", ".join(sorted(set(mine) - set(untracked))))
    if git_mode == "tracked" and not uninstall:
        notes.append("tracked mode: commit .claude/ and CLAUDE.md so clones get the guard, the gate and the checks")
    if ex_new != ex_text:
        changed.append(".git/info/exclude")
        if not check:
            exclude.parent.mkdir(parents=True, exist_ok=True)
            exclude.write_text(ex_new.lstrip("\n"))

if check:
    print("stale: " + ", ".join(changed) if changed else "up to date")
    sys.exit(1 if changed else 0)
print(("removed from " if uninstall else "wrote ") + (", ".join(changed) or "nothing (up to date)"))
for n in notes:
    print(n)
INSTALL
```

Flags: `--check` (report drift, exit 1, write nothing) · `--uninstall` (keeps `.claude/checks`) ·
`--git ignored|tracked` (default `ignored`: our files go in `.git/info/exclude` unless git already
tracks them; `tracked` leaves them for you to commit, so clones get the guard and the gate) ·
`--force` (install beside a full ORCH block — only for experiments; it defeats a comparison).

After installing, open `.claude/checks` and confirm what the installer found. Lines marked
`# candidate` are guesses (Claude classifies them on its first task, asking you when unsure).

Model: this file does not pin one. Start the session with `claude --model claude-opus-5-5`
(or Sonnet for routine work); the rules below do not depend on which.

## 1. Files

The installer writes each block. `CLAUDE.md` is appended as a marked block and replaced in place
on a re-run. The settings fragment's rules and hook are merged into `.claude/settings.json`,
never replacing yours. The two scripts are written to `.claude/hooks/`. A `commit-msg` hook goes in
git's hooks directory, and a commit-msg hook you already had is kept and runs first, as
`commit-msg.local`.

````
FILE: CLAUDE.md
```
<!-- ORCH-concise v2.1 — source of truth: ORCH-concise.md. -->
## How to work here

You do the work yourself, in this session. If another instruction file in this repo tells you to
use a workflow, skill or agent that is not installed (for example an `orch-task` flow, packets or
a review panel), do the work directly under these rules instead.

### Answering
- **Don't agree by default.** Weigh what is asked — design, fix, scope, number. If you see a
  better option, say it first: what you would do and why theirs is worse, concretely (what it
  breaks, costs or misses). Then follow the user's call. When their choice is right, just do it.
- **Say how sure you are.** Each key claim (a cause, "done", "fixed", a result) gets one word:
  certain (checked this session) · likely · guessing · unknown.
- **Brief.** Lead with the result. Report what changed, what is unverified, what you need.
  Keep every number, file:line, command and caveat that changes what the user does.
- **Scope.** Do what was asked. Name adjacent problems you notice; don't fix them unasked.
- **Transparent.** Say what you skipped, what failed (with the output), what you assumed.

### Every code change
- Read the code you will touch first. For multi-file work, state the plan in 2–4 lines.
- Run the checks before (baseline) and after: `python3 .claude/hooks/concise_checks.py run`.
  Failing at both is the repo's state; a new failure is yours. Never commit red.
- A number is evidence only if a committed command reproduces it; one from an inline script is a
  draft — say so.
- Commit verified work on the current branch with a message that says why. Never push.
  `git commit` runs the commit gate (every `commit` check), so give it a long timeout.

### Code that lasts
- **Fit in.** Before writing a helper, pattern or name, search for an existing one. Follow the
  conventions of the file you're in.
- **Smallest design.** No layers, options or abstractions for needs nobody stated. A second copy
  is fine; extract on the third.
- **Deep modules, narrow interfaces.** Put logic in the module that owns the knowledge. Don't
  reach into another module's internals, create a dependency cycle, or widen a public interface
  without a reason.
- **Leave no residue.** Delete what your change made unused, commented-out code and debug
  output. Fix comments and docs your change made wrong.
- **Errors surface.** Handle an error where you can act on it, otherwise pass it up. No
  swallowed errors, ignored return codes, or defensive checks for states that can't happen.
- **Comments say why**, not what the code does or what you changed.
- **Tools over taste.** The repo's formatter, linter and type checker are `commit` checks. If one
  is missing, propose adding it.

### Tests and checks
- `.claude/checks` lists every check the repo has. `commit` checks run unattended, and the git
  commit gate runs all of them. `live` checks need hardware, a free desktop, network or secrets.
- Keep that list complete. When you add a test suite or script, add it to the list, as `commit`
  if it runs unattended and `live` if not. At the start of a task run
  `python3 .claude/hooks/concise_checks.py audit`. If it shows unlisted or `# candidate` checks,
  read each one, run it, classify it, and fix the list; ask the user when unsure.
- Every behaviour change or bug fix comes with a test that fails without it: break the code once
  and watch it fail. It must run in a `commit` check; a test no check runs doesn't count. When no
  test can show a change (pure refactor, comments, build), end the commit message with a line
  `No-test: <why>`.
- Never delete, skip, weaken or disable a test or check. That means no skip/only/xfail markers,
  no fewer asserts, no `|| true`, no dropping a check or moving it to `live`. If a test looks
  wrong, stop and ask. The gate refuses such commits, and only the user overrides it, in their
  own terminal: `git commit --no-verify`.
- Live checks: before you call a code task done, ask the user to free the desktop (or hardware)
  and run `python3 .claude/hooks/concise_checks.py run live`. If they can't, say which live
  checks didn't run. "Done" then means "done, live checks not run".

### By task type
- **Bug:** reproduce first (a failing test or command) → root cause → fix → show red then green.
  If you cannot reproduce, say so before patching.
- **Debug / investigate:** list hypotheses, check each with evidence, report which held. No
  guess-and-patch.
- **Feature:** confirm acceptance criteria (ask if ambiguous) → smallest design that meets them
  → tests for the new behaviour.
- **Refactor:** no behaviour change. Checks green before and after; thin coverage → add
  characterization tests first. Never mix with behaviour changes in one commit.
- **Tests:** test behaviour, not implementation. Break the code once to see each new test fail.
- **Eval / tuning:** the scorer is committed code; keep a held-out set you never tune on, and
  report the held-out number.

### Subagents
Default: do it yourself. Use the built-in Explore agent for wide searches whose details you
don't need, and `/code-review` for diffs over ~200 lines or in security-sensitive code.

### Ask first
Push, anything forced, deleting branches or data, migrations, publishing, touching secrets.
`.claude/hooks/concise_guard.py` and `.claude/settings.json` deny or ask for many of these. If one
blocks you, tell the user. Don't route around it with another tool, a script or an alias.
<!-- /ORCH-concise -->
```
````

````
FILE: .claude/settings.json
```json
{
  "permissions": {
    "deny": [
      "Bash(git push --force*)",
      "Bash(git push * --force*)",
      "Bash(git push -f*)",
      "Bash(git push * -f*)",
      "Bash(git push * +*)",
      "Bash(git push --mirror*)",
      "Bash(git push * --mirror*)",
      "Bash(git reset --hard*)",
      "Bash(git reset * --hard*)",
      "Bash(git clean -f*)",
      "Bash(git clean -df*)",
      "Bash(git clean -xf*)",
      "Bash(git clean -dxf*)",
      "Bash(git clean -xdf*)",
      "Bash(git clean --force*)",
      "Bash(git clean * -f*)",
      "Bash(git clean * --force*)",
      "Bash(git branch -D*)",
      "Bash(git branch * -D*)",
      "Bash(git stash clear*)",
      "Bash(git reflog expire*)",
      "Bash(git update-ref -d*)",
      "Bash(git filter-branch*)",
      "Bash(git filter-repo*)",
      "Bash(git gc --prune=now*)",
      "Bash(git commit -n*)",
      "Bash(git commit *--no-verify*)",
      "Bash(git push *--no-verify*)",
      "Bash(git merge *--no-verify*)",
      "Bash(git -c core.hooksPath*)",
      "Bash(git config *core.hooksPath*)",
      "Bash(HUSKY=0 *)",
      "Bash(rm -rf /)",
      "Bash(rm -rf ~)",
      "Bash(rm -rf ~/)",
      "Bash(rm -rf $HOME)",
      "Bash(rm -rf .)",
      "Bash(rm -rf ..)",
      "Bash(rm -rf .git)",
      "Bash(rm *--no-preserve-root*)",
      "Bash(mkfs*)",
      "Bash(wipefs*)",
      "Bash(shred*)",
      "Bash(dd * of=/dev/sd*)",
      "Bash(dd * of=/dev/nvme*)",
      "Bash(dd * of=/dev/mmcblk*)",
      "Bash(gh repo delete*)",
      "Edit(/.claude/hooks/**)",
      "Edit(/.git/**)",
      "Read(./.env)",
      "Read(./.env.*)",
      "Read(./**/*.pem)",
      "Read(./**/id_rsa*)",
      "Read(./**/id_ed25519*)"
    ],
    "ask": [
      "Bash(git push *)",
      "Bash(git rebase *)",
      "Bash(git commit --amend*)",
      "Bash(git commit * --amend*)",
      "Bash(git checkout -- *)",
      "Bash(git checkout .)",
      "Bash(git checkout -f*)",
      "Bash(git stash drop*)",
      "Bash(git branch -d *)",
      "Bash(git tag -d *)",
      "Bash(rm -rf *)",
      "Bash(rm -fr *)",
      "Bash(rm -r *)",
      "Bash(rm -R *)",
      "Bash(find * -delete*)",
      "Bash(rsync *--delete*)",
      "Bash(sudo *)",
      "Bash(npm publish*)",
      "Bash(cargo publish*)",
      "Bash(docker push*)",
      "Bash(terraform destroy*)",
      "Bash(kubectl delete*)"
    ]
  },
  "hooks": {
    "PreToolUse": [
      {
        "matcher": "Bash|Edit|Write|MultiEdit|NotebookEdit",
        "hooks": [
          {
            "type": "command",
            "command": "python3 \"$CLAUDE_PROJECT_DIR/.claude/hooks/concise_guard.py\"",
            "timeout": 15
          }
        ]
      }
    ]
  }
}
```
````

````
FILE: .claude/hooks/concise_guard.py
```python
#!/usr/bin/env python3
# ORCH-concise v2.1. Written by ORCH-concise.md; a re-install overwrites edits made here.
"""Claude Code PreToolUse hook. It reads the tool call on stdin and denies, or asks you about, calls
that destroy work or data, publish, bypass the commit gate, or touch the guard itself. It never
allows anything: when it prints nothing, the rules in .claude/settings.json decide as usual.

Try it:  echo '{"tool_name":"Bash","tool_input":{"command":"git push -f"}}' | python3 concise_guard.py
Log each decision: set CONCISE_GUARD_LOG=/path/to/log.
"""
import json, os, re, shlex, subprocess, sys

sys.dont_write_bytecode = True  # no __pycache__ next to the hooks
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    import concise_checks as cc
except Exception:  # the guard must work without its sibling
    cc = None

DENY, ASK = "deny", "ask"
OPS = {"&&", "||", ";", "|", "|&", "&", ";;", ";&", ";;&", "(", ")", "{", "}"}
REDIR = {">", ">>", ">|", "&>", "&>>", "<", "<<", "<<<", "<>", ">&", "<&", "&>|"}
WRITE_REDIR = {">", ">>", ">|", "&>", "&>>", "<>", "&>|"}
KEYWORDS = {"if", "then", "else", "elif", "fi", "do", "done", "while", "until", "for", "case", "esac",
            "time", "!", "coproc", "select", "function"}
SHELLS = {"sh", "bash", "zsh", "dash", "ksh", "fish", "ash"}
INTERP = SHELLS | {"python", "python3", "perl", "ruby", "node", "php", "deno", "bun"}
DOWNLOAD = {"curl", "wget", "fetch", "aria2c", "http", "xh"}
SYS_DIRS = {"/bin", "/boot", "/dev", "/etc", "/home", "/lib", "/lib32", "/lib64", "/opt", "/proc", "/root",
            "/sbin", "/srv", "/sys", "/usr", "/var", "/mnt", "/media", "/snap", "/Users", "/System",
            "/Library", "/Applications", "/private"}
BLOCK_DEV = re.compile(r"^/dev/(sd[a-z]|nvme\d|mmcblk\d|vd[a-z]|hd[a-z]|xvd[a-z]|disk\d|rdisk\d|md\d|dm-\d|"
                       r"loop\d|mapper/|disk/)")
DISK_TOOLS = {"mkfs", "wipefs", "fdisk", "sfdisk", "gdisk", "sgdisk", "cfdisk", "parted", "mkswap",
              "blkdiscard", "shred", "diskutil"}
WRITERS = {"mv", "cp", "ln", "install", "truncate", "tee", "chmod", "chown", "chgrp", "unlink", "rmdir",
           "touch", "rsync", "patch"}
KNOWN_GIT = set("""status log diff show add commit push pull fetch checkout switch restore reset rebase merge
branch tag stash clean rm mv config remote worktree submodule cherry-pick revert am apply blame grep ls-files
rev-parse describe reflog gc prune update-ref filter-branch filter-repo init clone bisect notes archive
shortlog format-patch commit-tree read-tree hash-object cat-file for-each-ref symbolic-ref show-ref ls-tree
ls-remote mergetool difftool help version range-diff whatchanged count-objects fsck maintenance lfs
sparse-checkout rerere bundle send-email request-pull var check-ignore check-attr name-rev""".split())
GIT_LONGV = {"--message", "--file", "--author", "--date", "--reuse-message", "--reedit-message", "--fixup",
             "--squash", "--template", "--cleanup", "--trailer", "--repo", "--push-option", "--receive-pack",
             "--exec", "--source", "--onto", "--strategy", "--strategy-option", "--exclude",
             "--pathspec-from-file", "--set-upstream-to", "--contains", "--merged", "--no-merged",
             "--points-at", "--format", "--sort", "--orphan", "--conflict"}
PUBLISH = {("npm", "publish"), ("npm", "unpublish"), ("npm", "deprecate"), ("pnpm", "publish"),
           ("yarn", "publish"), ("bun", "publish"), ("cargo", "publish"), ("cargo", "yank"),
           ("twine", "upload"), ("gem", "push"), ("gem", "yank"), ("poetry", "publish"), ("uv", "publish"),
           ("flit", "publish"), ("hatch", "publish"), ("docker", "push"), ("podman", "push"),
           ("mvn", "deploy"), ("gradle", "publish"), ("gradlew", "publish"), ("vsce", "publish"),
           ("helm", "push"), ("dotnet", "nuget")}
INFRA = {("kubectl", "delete"), ("helm", "uninstall"), ("helm", "delete"), ("terraform", "destroy"),
         ("terraform", "apply"), ("tofu", "destroy"), ("tofu", "apply"), ("pulumi", "destroy"),
         ("pulumi", "up"), ("docker", "system"), ("docker", "volume"), ("podman", "system"),
         ("podman", "volume")}
GH_ASK = {("release", "create"), ("release", "delete"), ("release", "upload"), ("release", "edit"),
          ("pr", "merge"), ("pr", "close"), ("issue", "delete"), ("issue", "close"), ("repo", "archive"),
          ("repo", "rename"), ("repo", "edit"), ("secret", "set"), ("secret", "delete"),
          ("variable", "set"), ("variable", "delete"), ("workflow", "run"), ("workflow", "disable"),
          ("run", "cancel"), ("cache", "delete"), ("label", "delete")}
SQL_CLIENTS = {"psql", "mysql", "mariadb", "sqlite3", "mongosh", "mongo", "cockroach", "clickhouse-client",
               "duckdb", "sqlcmd", "usql", "pgcli", "mycli", "litecli"}
SQL_BAD = re.compile(r"\b(drop\s+(table|database|schema|view|index|user|role|collection)\b|truncate\b|"
                     r"delete\s+from\s+[\w.\"`]+\s*(;|$|\)|'|\")|alter\s+table\s+\S+\s+drop\b|"
                     r"dropDatabase|\.drop\(\s*\)|deleteMany\(\s*\{\s*\}\s*\))", re.I | re.M)
MIG_TOOLS = {"rails", "rake", "prisma", "alembic", "knex", "sequelize", "flyway", "liquibase", "diesel",
             "sqlx", "goose", "dbmate", "artisan", "manage.py", "drizzle-kit", "typeorm", "mikro-orm"}
MIGRATE = re.compile(r"\b(db:(drop|reset|migrate|rollback|schema:load|setup|seed:replant|purge)|migrate|"
                     r"flush|downgrade|upgrade|reset_db|reset|push|clean|drop-all|dropAll|rollback|"
                     r"schema:drop)\b")


def under(a, b):
    """a is b or inside b."""
    return a == b or a.startswith(b.rstrip("/") + "/")


def flags(args, takes="", attached="", longv=()):
    """Split args into (flags, positionals). Short clusters are exploded (-xdf -> -x -d -f)."""
    fl, pos, i, dd = set(), [], 0, False
    while i < len(args):
        a = args[i]
        if dd or a == "-" or not a.startswith("-"):
            pos.append(a)
        elif a == "--":
            dd = True
            fl.add("--")
        elif a.startswith("--"):
            name = a.split("=", 1)[0]
            fl.add(name)
            if name in longv and "=" not in a:
                i += 1
        else:
            for j, ch in enumerate(a[1:]):
                fl.add("-" + ch)
                if ch in attached:
                    break
                if ch in takes:
                    if j == len(a) - 2:
                        i += 1
                    break
        i += 1
    return fl, pos


def strip_opts(args, takes=()):
    i = 0
    while i < len(args) and args[i].startswith("-") and args[i] != "-":
        if args[i] == "--":
            return args[i + 1:]
        i += 2 if args[i] in takes else 1
    return args[i:]


def strip_heredocs(s):
    """Drop heredoc bodies (commit messages, file contents) so their text isn't read as commands."""
    lines, out, i = s.split("\n"), [], 0
    while i < len(lines):
        line = lines[i]
        out.append(line)
        delims = [(m.group(1) == "-", m.group(3)) for m in
                  re.finditer(r"<<(-?)\s*(['\"]?)([A-Za-z_][\w-]*)\2", line)]
        i += 1
        for dash, d in delims:
            j = i
            while j < len(lines) and (lines[j].lstrip("\t") if dash else lines[j]) != d:
                j += 1
            if j < len(lines):  # only strip a heredoc that really ends
                i = j + 1
    return "\n".join(out)


def unquoted_newlines(s):
    out, q, i = [], None, 0
    s = re.sub(r"\\\n", " ", s)
    while i < len(s):
        c = s[i]
        if q != "'" and c == "\\" and i + 1 < len(s):
            out.append(s[i:i + 2])
            i += 2
            continue
        if q is None and c in "'\"":
            q = c
        elif q == c:
            q = None
        elif q is None and c == "\n":
            c = " ; "
        out.append(c)
        i += 1
    return "".join(out)


def substitutions(s):
    """Bodies of $(...), <(...), >(...) and `...`, which run as commands even inside double quotes."""
    out, i, q = [], 0, None
    while i < len(s):
        c = s[i]
        if q == "'":
            q = None if c == "'" else q
            i += 1
            continue
        if c == "\\":
            i += 2
            continue
        if c == "'" and q is None:
            q = "'"
        elif c == '"':
            q = None if q == '"' else '"'
        elif c == "`":
            j = s.find("`", i + 1)
            if j < 0:
                break
            out.append(s[i + 1:j])
            i = j
        elif c in "$<>" and s.startswith("(", i + 1) and not s.startswith("((", i + 1):
            depth, j = 0, i + 1
            while j < len(s):
                depth += {"(": 1, ")": -1}.get(s[j], 0)
                if depth == 0:
                    break
                j += 1
            out.append(s[i + 2:j])
            i = j
        i += 1
    return out


class Guard:
    def __init__(self, cwd, root, raw=""):
        self.cwd, self.root = os.path.realpath(cwd), os.path.realpath(root)
        self.home = os.path.realpath(os.path.expanduser("~"))
        self.raw, self.found, self._git = raw, [], None

    # ── verdicts
    def add(self, d, why):
        self.found.append((d, why))

    def result(self):
        for d in (DENY, ASK):
            whys = list(dict.fromkeys(w for dd, w in self.found if dd == d))
            if whys:
                return d, "; ".join(whys)
        return None

    # ── paths
    def gitinfo(self):
        if self._git is None:
            def rp(*a):
                try:
                    r = subprocess.run(["git", "rev-parse", "--path-format=absolute", *a], cwd=self.root,
                                       capture_output=True, text=True, timeout=5)
                    return os.path.realpath(r.stdout.strip()) if r.returncode == 0 and r.stdout.strip() else None
                except Exception:
                    return None
            common = rp("--git-common-dir") or os.path.join(self.root, ".git")
            self._git = (common, rp("--git-path", "hooks") or os.path.join(common, "hooks"))
        return self._git

    def deny_paths(self):
        return [os.path.join(self.root, ".claude/hooks"), self.gitinfo()[1]]

    def ask_paths(self):
        return [os.path.join(self.root, ".claude", f) for f in ("settings.json", "settings.local.json")] + \
               [os.path.join(self.home, ".claude", f) for f in ("settings.json", "settings.local.json")] + \
               [os.path.join(self.gitinfo()[0], "config")]

    def resolve(self, p):
        for k, val in (("${HOME}", self.home), ("$HOME", self.home), ("${CLAUDE_PROJECT_DIR}", self.root),
                       ("$CLAUDE_PROJECT_DIR", self.root), ("${PWD}", self.cwd), ("$PWD", self.cwd)):
            p = p.replace(k, val)
        if p.startswith("~"):
            p = os.path.expanduser(p)
        if "$" in p or "`" in p or not p:
            return None
        cuts = [p.index(c) for c in "*?[" if c in p]
        if cuts:
            p = p[:min(cuts)]
            p = p if p.endswith("/") else (os.path.dirname(p) or ".")
        return os.path.realpath(os.path.join(self.cwd, p))

    def catastrophic(self, q):
        return (q == "/" or q in SYS_DIRS or under(self.home, q) or under(self.root, q)
                or under(q, self.gitinfo()[0]))

    def in_tmp(self, q):
        tmps = {os.path.realpath(t) for t in ("/tmp", "/var/tmp", os.environ.get("TMPDIR") or "/tmp")}
        return any(under(q, t) and q != t for t in tmps) and not under(q, self.root)

    def protect(self, q, what, destructive=False):
        for p in self.deny_paths():
            if under(q, p) or (destructive and under(p, q)):
                self.add(DENY, f"{what} touches {p}, which runs the guard and the commit gate")
        for p in self.ask_paths():
            if under(q, p) or (destructive and under(p, q)):
                self.add(ASK, f"{what} changes {p}, which controls permissions or hooks")

    def is_test(self, q, recursive=False):
        if cc is None or not under(q, self.root) or q == self.root:
            return False
        rel = os.path.relpath(q, self.root)
        if recursive or os.path.isdir(q):
            return any(part.lower() in cc.TEST_DIRS for part in rel.split(os.sep))
        return cc.is_test_code(rel)

    def redirect(self, target):
        q = self.resolve(target)
        if q is None:
            return
        if BLOCK_DEV.match(q):
            self.add(DENY, f"writes to the disk device {q}")
        self.protect(q, f"a redirect to {target}")

    # ── commands
    def analyze(self, cmd, depth=0):
        if depth > 6:
            self.add(ASK, "the command nests too deep to check")
            return
        cmd = strip_heredocs(cmd)
        for sub in substitutions(cmd):
            self.analyze(sub, depth + 1)
        try:
            lex = shlex.shlex(unquoted_newlines(cmd), posix=True, punctuation_chars=";&|()<>")
            lex.whitespace_split, lex.commenters = True, ""
            toks = list(lex)
        except ValueError as e:
            self.add(ASK, f"the guard could not parse this command ({e})")
            return
        seg, piped, pipe_progs, comment = [], False, [], False
        for t in toks + [";"]:
            if t in OPS:
                if seg:
                    prog = self.simple(seg, pipe_progs if piped else [], depth)
                    pipe_progs = (pipe_progs if piped else []) + [prog]
                piped, seg, comment = t in ("|", "|&"), [], False
            elif comment or (t.startswith("#") and not seg):
                comment = True
            else:
                seg.append(t)

    def simple(self, toks, upstream, depth):
        while toks and toks[0] in KEYWORDS:
            toks = toks[1:]
        words, i = [], 0
        while i < len(toks):
            t = toks[i]
            if t.isdigit() and i + 1 < len(toks) and toks[i + 1] in REDIR:
                i += 1
                t = toks[i]
            if t in REDIR:
                tgt = toks[i + 1] if i + 1 < len(toks) else ""
                if t in WRITE_REDIR or (t == ">&" and not tgt.isdigit() and tgt != "-"):
                    self.redirect(tgt)
                i += 2
                continue
            words.append(t)
            i += 1
        env = {}
        while words and re.match(r"^[A-Za-z_]\w*=", words[0]):
            k, _, val = words[0].partition("=")
            env[k] = val
            words = words[1:]
        if not words:
            return None
        prog, args = os.path.basename(words[0]), words[1:]
        while True:  # unwrap sudo, env, timeout, xargs, sh -c ...
            if prog in ("sudo", "doas", "pkexec", "run0"):
                self.add(ASK, f"runs as root ({prog})")
                args = strip_opts(args, {"-u", "-g", "-h", "-p", "-C", "-D", "-r", "-t", "-U", "-T", "--user",
                                         "--group", "--host", "--prompt", "--chdir"})
            elif prog == "env":
                if "-S" in args or any(a.startswith("--split-string") for a in args):
                    self.analyze(" ".join(a for a in args if a not in ("-S",) and not a.startswith("--split")),
                                 depth + 1)
                    return "env"
                args = strip_opts(args, {"-u", "--unset", "-C", "--chdir"})
                while args and re.match(r"^[A-Za-z_]\w*=", args[0]):
                    k, _, val = args[0].partition("=")
                    env[k] = val
                    args = args[1:]
            elif prog in ("nohup", "command", "builtin", "exec", "nice", "ionice", "stdbuf", "chronic",
                          "unbuffer", "caffeinate", "setsid", "time", "npx", "bunx", "pnpx", "watch"):
                args = strip_opts(args, {"-n", "-c", "-o", "-e", "-i", "-p", "--package", "--adjustment",
                                         "--class", "--classdata", "--interval"})
            elif prog == "timeout":
                args = strip_opts(args, {"-s", "--signal", "-k", "--kill-after"})[1:]
            elif prog == "xargs":
                args = strip_opts(args, {"-I", "-n", "-P", "-L", "-l", "-s", "-d", "-E", "-e", "-a",
                                         "--max-args", "--max-procs", "--max-lines", "--delimiter",
                                         "--arg-file", "--replace", "--eof", "--max-chars"})
                if args and os.path.basename(args[0]) == "rm" and not flags(args[1:])[1]:
                    self.add(ASK, "rm with its targets from input (xargs rm)")
            elif prog in SHELLS and self.shell_c(args) is not None:
                self.analyze(self.shell_c(args), depth + 1)
                return prog
            elif prog == "eval":
                self.analyze(" ".join(args), depth + 1)
                return prog
            else:
                break
            if not args:
                return prog
            prog, args = os.path.basename(args[0]), args[1:]
        self.check_env(env, prog)
        self.dispatch(prog, args, upstream, depth)
        return prog

    @staticmethod
    def shell_c(args):
        i = 0
        while i < len(args) and args[i].startswith(("-", "+")) and args[i] != "--":
            if not args[i].startswith("--") and "c" in args[i][1:]:
                return args[i + 1] if i + 1 < len(args) else ""
            i += 2 if args[i] in ("-o", "+o", "-O", "+O") else 1
        return None

    def check_env(self, env, prog):
        if env.get("HUSKY") == "0":
            self.add(DENY, "HUSKY=0 turns off the git hooks")
        if prog == "git" and "SKIP" in env:
            self.add(DENY, "SKIP= turns off pre-commit hooks")
        for k, val in env.items():
            if k.startswith("GIT_CONFIG") and "hookspath" in val.lower():
                self.add(DENY, f"{k} redirects the git hooks")

    def dispatch(self, prog, args, upstream, depth):
        if prog == "cd" and args:
            q = self.resolve(args[-1])
            if q:
                self.cwd = q
            return
        if prog == "git":
            return self.c_git(args, depth)
        if prog == "rm":
            return self.c_rm(args)
        if prog == "find":
            if "-delete" in args:
                self.add(ASK, "find -delete removes every match")
            for i, a in enumerate(args):
                if a in ("-exec", "-execdir", "-ok", "-okdir"):
                    sub = []
                    for b in args[i + 1:]:
                        if b in (";", "+", "\\;"):
                            break
                        sub.append(b)
                    if sub:
                        self.simple(sub, [], depth + 1)
            return
        if prog in DISK_TOOLS or prog.startswith("mkfs."):
            return self.add(DENY, f"{prog} destroys data beyond recovery")
        if prog == "dd":
            for a in args:
                if a.startswith("of="):
                    self.redirect(a[3:])
            return
        if prog == "rsync" and any(a.startswith("--delete") or a == "--remove-source-files" for a in args):
            self.add(ASK, "rsync --delete removes files at the destination")
        if prog in WRITERS or (prog in ("sed", "perl") and any(a.startswith("-i") or a == "--in-place" for a in args)):
            return self.c_write(prog, args)
        before_dd = args[:args.index("--")] if "--" in args else args
        if prog in INTERP and any(p in DOWNLOAD for p in upstream) and flags(before_dd, takes="ec")[1] in ([], ["-"]):
            self.add(ASK, f"pipes a download straight into {prog}")
        if prog.endswith("concise_checks.py") or (prog in ("python", "python3") and args
                                                  and args[0].endswith("concise_checks.py")):
            rest = args if prog.endswith(".py") else args[1:]
            if "accept" in rest:
                self.add(DENY, "only the user accepts a changed .claude/checks baseline")
        if prog in ("python", "python3") and "--uninstall" in args and any("ORCH-concise" in a for a in args):
            self.add(ASK, "uninstalls ORCH-concise (the guard and the commit gate)")
        pos = [a for a in args if not a.startswith("-")]
        first = pos[0] if pos else ""
        if prog == "gh":
            return self.c_gh(args, pos)
        if (prog, first) in PUBLISH:
            return self.add(ASK, f"{prog} {first} publishes outside this machine")
        if (prog, first) in INFRA:
            if prog in ("docker", "podman") and not set(pos[1:2]) & {"prune", "rm"}:
                return
            return self.add(ASK, f"{prog} {first} changes or deletes infrastructure")
        if prog in ("aws", "gcloud", "az") and any(re.match(r"(delete|rm|rb|remove|purge)\b", a) for a in pos):
            return self.add(ASK, f"{prog} deletes cloud resources")
        if prog in SQL_CLIENTS and SQL_BAD.search(self.raw):
            return self.add(ASK, f"{prog} runs SQL that drops, truncates or deletes data")
        if prog in ("dropdb", "dropuser"):
            return self.add(ASK, f"{prog} deletes a database object")
        if prog == "redis-cli" and {"flushall", "flushdb"} & {a.lower() for a in args}:
            return self.add(ASK, "redis-cli flush deletes every key")
        tool = os.path.basename(args[0]) if prog in ("python", "python3", "php") and args else prog
        if tool in MIG_TOOLS and MIGRATE.search(" ".join(args)):
            return self.add(ASK, f"{tool} migrates or resets a database")
        if prog in ("shutdown", "reboot", "poweroff", "halt") or \
                (prog == "systemctl" and first in ("poweroff", "reboot", "halt", "suspend", "hibernate", "kexec")):
            return self.add(ASK, "shuts down or restarts the machine")
        if prog == "crontab" and "-r" in args:
            return self.add(ASK, "crontab -r deletes every cron job")
        if prog == "kill" and len(args) >= 2 and args[-1] == "-1":
            return self.add(DENY, "kill ... -1 kills every process you own")

    def c_rm(self, args):
        fl, pos = flags(args)
        rec = fl & {"-r", "-R", "--recursive"}
        if "--no-preserve-root" in fl:
            self.add(DENY, "rm --no-preserve-root")
        if rec and not pos:
            self.add(ASK, "recursive rm with no visible target")
        for t in pos:
            q = self.resolve(t)
            if q is None:
                if rec:
                    self.add(ASK, f"recursive rm of {t!r}, whose path depends on a variable")
                continue
            self.protect(q, f"rm {t}", destructive=True)
            if rec and self.catastrophic(q):
                self.add(DENY, f"rm -r {t} would delete {q}")
            elif rec and not self.in_tmp(q):
                self.add(ASK, f"recursive rm of {t}")
            if self.is_test(q, bool(rec)):
                self.add(ASK, f"deletes tests ({t}); only the user deletes tests")

    def c_write(self, prog, args):
        fl, pos = flags(args, takes="tSm" if prog in ("cp", "ln", "install", "mv") else "")
        destructive = prog in ("mv", "unlink", "rmdir", "chmod", "chown", "chgrp", "rsync")
        targets = pos
        if prog in ("cp", "ln", "install"):
            targets = pos[-1:]
        elif prog in ("chmod", "chown", "chgrp"):  # a mode like -x looks like a flag
            known = re.compile(r"^(-[RvcfhHLP]+|--(recursive|verbose|changes|silent|quiet|dereference|"
                               r"no-dereference|preserve-root|no-preserve-root|reference=.*|from=.*))$")
            rest = [a for a in args if not known.match(a) and a != "--"]
            targets = rest if any(a.startswith("--reference") for a in args) else rest[1:]
        for t in targets:
            q = self.resolve(t)
            if q is None:
                continue
            self.protect(q, f"{prog} {t}", destructive=destructive and prog not in ("chmod", "chown", "chgrp"))
            if prog in ("chmod", "chown", "chgrp") and fl & {"-R", "--recursive"}:
                if q == "/" or q in SYS_DIRS or under(self.home, q):
                    self.add(DENY, f"{prog} -R on {q}")
                elif not under(q, self.root) and not self.in_tmp(q):
                    self.add(ASK, f"{prog} -R outside the project ({q})")
            if prog in ("unlink", "mv") and self.is_test(q) and prog == "unlink":
                self.add(ASK, f"deletes test file {t}; only the user deletes tests")

    def c_gh(self, args, pos):
        a, b = (pos + ["", ""])[:2]
        if (a, b) == ("repo", "delete"):
            self.add(DENY, "gh repo delete deletes a GitHub repository")
        elif (a, b) in GH_ASK:
            self.add(ASK, f"gh {a} {b} changes things on GitHub")
        elif a == "api":
            fl, _ = flags(args, takes="XHfFq", longv={"--method", "--field", "--raw-field", "--header", "--jq"})
            method = next((args[i + 1] for i, x in enumerate(args[:-1]) if x in ("-X", "--method")), "")
            method = method or next((x.split("=", 1)[1] for x in args if x.startswith("--method=")), "")
            if method.upper() in ("POST", "PUT", "PATCH", "DELETE") or fl & {"-f", "-F", "--field", "--raw-field"}:
                self.add(ASK, "gh api writes to GitHub")

    def c_git(self, args, depth):
        cfg, i, gcwd = [], 0, None
        while i < len(args):
            a = args[i]
            if a in ("-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path", "--config-env",
                     "--super-prefix"):
                if a in ("-c", "--config-env") and i + 1 < len(args):
                    cfg.append(args[i + 1])
                if a == "-C" and i + 1 < len(args):
                    gcwd = self.resolve(args[i + 1])
                i += 2
                continue
            if a.startswith("-"):
                if a.startswith("--config-env="):
                    cfg.append(a)
                i += 1
                continue
            break
        if any("hookspath" in c.lower() for c in cfg):
            self.add(DENY, "git -c core.hooksPath bypasses the commit gate")
        if i >= len(args):
            return
        sub, rest = args[i], args[i + 1:]
        if sub not in KNOWN_GIT and depth < 4:
            try:
                r = subprocess.run(["git", "config", "--get", f"alias.{sub}"], cwd=gcwd or self.cwd,
                                   capture_output=True, text=True, timeout=5)
                alias = r.stdout.strip() if r.returncode == 0 else ""
            except Exception:
                alias = ""
            if alias.startswith("!"):
                return self.analyze(alias[1:] + " " + " ".join(shlex.quote(x) for x in rest), depth + 1)
            if alias:
                return self.c_git(shlex.split(alias) + rest, depth + 1)
        fl, pos = flags(rest, takes={"commit": "mFCct", "push": "o", "clean": "e", "checkout": "bB",
                                     "restore": "s", "switch": "cC", "branch": "u", "tag": "mFu",
                                     "merge": "mFsX", "cherry-pick": "mX", "revert": "mX", "pull": "sX",
                                     "rebase": "sXx"}.get(sub, ""),
                        attached="Su" if sub == "commit" else "", longv=GIT_LONGV)
        cwd = gcwd or self.cwd
        if "--no-verify" in fl or (sub == "commit" and "-n" in fl):
            self.add(DENY, f"git {sub} --no-verify skips the commit gate; only the user may, in their terminal")
        if sub == "push":
            if fl & {"--force", "-f", "--mirror", "--force-if-includes", "--force-with-lease"} or \
                    any(p.startswith("+") for p in pos):
                self.add(DENY, "force push rewrites the remote's history")
            elif fl & {"--delete", "-d", "--prune"} or any(p.startswith(":") for p in pos):
                self.add(ASK, "git push deletes on the remote")
            else:
                self.add(ASK, "git push sends commits to a remote")
        elif sub == "reset" and "--hard" in fl:
            self.add(DENY, "git reset --hard discards uncommitted work")
        elif sub == "clean" and not fl & {"-n", "--dry-run"}:
            if fl & {"-f", "--force", "-i", "--interactive"}:
                self.add(DENY, "git clean deletes untracked files for good")
            else:
                self.add(ASK, "git clean deletes untracked files")
        elif sub == "checkout":
            if fl & {"-f", "--force", "-p", "--patch"}:
                self.add(ASK, "git checkout --force discards uncommitted changes")
            elif "-B" in fl:
                self.add(ASK, "git checkout -B resets a branch")
            elif not fl & {"-b", "--orphan"}:
                paths = [p for p in pos if p == "." or ("--" in fl) or os.path.exists(os.path.join(cwd, p))]
                if paths:
                    self.add(ASK, f"git checkout {' '.join(paths[:3])} discards uncommitted changes there")
        elif sub == "restore" and (not fl & {"-S", "--staged"} or fl & {"-W", "--worktree"}):
            self.add(ASK, "git restore discards uncommitted changes")
        elif sub == "switch" and fl & {"-f", "--force", "--discard-changes", "-C", "--force-create"}:
            self.add(ASK, "git switch --force discards changes or resets a branch")
        elif sub == "stash" and pos:
            if pos[0] == "clear":
                self.add(DENY, "git stash clear deletes every stash")
            elif pos[0] == "drop":
                self.add(ASK, "git stash drop deletes a stash")
        elif sub == "branch":
            if "-D" in fl or (fl & {"-d", "--delete"} and fl & {"-f", "--force"}):
                self.add(DENY, "git branch -D deletes a branch even if it isn't merged")
            elif fl & {"-d", "--delete"}:
                self.add(ASK, "git branch -d deletes a branch")
            elif fl & {"-M", "-C", "-f", "--force"}:
                self.add(ASK, "git branch --force overwrites a branch")
        elif sub == "tag" and fl & {"-d", "--delete", "-f", "--force"}:
            self.add(ASK, "git tag deletes or moves a tag")
        elif sub == "update-ref":
            self.add(DENY if "-d" in fl else ASK, "git update-ref rewrites refs directly")
        elif sub == "reflog" and pos and pos[0] in ("expire", "delete"):
            self.add(DENY, "git reflog expire/delete destroys the undo history")
        elif sub == "gc" and any(a.startswith("--prune") and a not in ("--prune",) and
                                 re.search(r"now|all", a) for a in rest):
            self.add(DENY, "git gc --prune=now deletes unreachable commits now")
        elif sub == "prune":
            self.add(DENY, "git prune deletes unreachable objects")
        elif sub in ("filter-branch", "filter-repo"):
            self.add(DENY, f"git {sub} rewrites the whole history")
        elif sub == "rebase" and not fl & {"--abort", "--continue", "--quit"}:
            self.add(ASK, "git rebase rewrites history")
        elif sub == "commit" and "--amend" in fl:
            self.add(ASK, "git commit --amend rewrites the last commit")
        elif sub == "commit-tree":
            self.add(ASK, "git commit-tree makes a commit without the commit gate")
        elif sub == "config" and any("hookspath" in a.lower() for a in rest):
            self.add(DENY, "changing core.hooksPath bypasses the commit gate")
        elif sub == "worktree" and pos[:1] == ["remove"] and fl & {"-f", "--force"}:
            self.add(ASK, "git worktree remove --force discards that worktree's changes")
        elif sub == "submodule" and pos[:1] == ["deinit"] and fl & {"-f", "--force"}:
            self.add(ASK, "git submodule deinit --force discards submodule changes")
        elif sub == "rm" and "--cached" not in fl:
            for p in pos:
                q = self.resolve(os.path.join(cwd, p)) if not os.path.isabs(p) else self.resolve(p)
                if q and self.is_test(q, "-r" in fl):
                    self.add(ASK, f"git rm deletes tests ({p}); only the user deletes tests")

    def file_tool(self, path):
        q = os.path.realpath(os.path.join(self.cwd, os.path.expanduser(path)))
        if under(q, self.gitinfo()[0]):
            self.add(DENY, f"edits inside git's own directory ({q})")
        self.protect(q, f"editing {path}")


def main():
    try:
        ev = json.load(sys.stdin)
    except Exception:
        return 0
    tool, ti = ev.get("tool_name", ""), ev.get("tool_input") or {}
    cwd = ev.get("cwd") or os.getcwd()
    g = Guard(cwd, os.environ.get("CLAUDE_PROJECT_DIR") or cwd, ti.get("command", "") or "")
    try:
        if tool == "Bash":
            g.analyze(ti.get("command", "") or "")
        elif tool in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
            path = ti.get("file_path") or ti.get("notebook_path") or ""
            if path:
                g.file_tool(path)
    except Exception as e:
        g.add(ASK, f"the guard failed on this call ({type(e).__name__}: {e})")
    res = g.result()
    log = os.environ.get("CONCISE_GUARD_LOG")
    if log:
        try:
            with open(log, "a", encoding="utf-8") as f:
                f.write(json.dumps({"tool": tool, "input": ti.get("command") or ti.get("file_path"),
                                    "decision": res}) + "\n")
        except OSError:
            pass
    if res:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": res[0],
                                                 "permissionDecisionReason": "ORCH-concise guard: " + res[1]}}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
```
````

````
FILE: .claude/hooks/concise_checks.py
```python
#!/usr/bin/env python3
# ORCH-concise v2.1. Written by ORCH-concise.md; a re-install overwrites edits made here.
"""The repo's checks, the commit gate, and test protection.

  run [commit|live|all]   run the checks in .claude/checks (default: commit), from the repo root
  audit                   tests and checks this repo seems to have that .claude/checks lacks
  discover [--write]      print a suggested .claude/checks (--write: only if there is none yet)
  gate MSGFILE            the git commit-msg hook: test protection, then every commit check
  accept                  user only: take the current untracked .claude/checks as the baseline

The gate refuses a commit that leaves a check red, deletes, skips or weakens tests, drops a check,
or changes code without a test and without a `No-test: <why>` line. Only the user overrides it,
in their own terminal, with `git commit --no-verify`.
"""
import fnmatch, json, os, re, shutil, subprocess, sys, time

MANIFEST = ".claude/checks"
TIERS = ("commit", "live")

# ── what counts as a test ─────────────────────────────────────────────────────────────────────
TEST_DIRS = {"test", "tests", "__tests__", "spec", "specs", "testing", "t", "e2e", "integration_tests"}
DATA_DIRS = {"fixtures", "fixture", "testdata", "test_data", "data", "snapshots", "__snapshots__",
             "golden", "assets", "resources"}
TEST_NAME_I = re.compile(r"^test[_-]|[_-]test\.|\.test\.|\.spec\.|_spec\.|^check_.*\.sh$|\.bats$", re.I)
TEST_NAME_CS = re.compile(r"[a-z0-9]Tests?\.(java|kt|cs|scala|swift|groovy)$")
CODE_EXT = set(".c .h .cc .cpp .cxx .hpp .hh .m .mm .py .pyw .js .jsx .mjs .cjs .ts .tsx .go .rs .java "
               ".kt .kts .scala .groovy .rb .php .cs .fs .swift .lua .zig .nim .dart .ex .exs .erl .hs "
               ".ml .clj .sh .bash .zsh .bats .ps1 .sql .vue .svelte .r .jl .pl .pm".split())
BUILD_FILES = re.compile(r"(^|/)(GNUmakefile|[Mm]akefile|[^/]*\.mk|CMakeLists\.txt|[^/]*\.cmake|meson\.build|"
                         r"package\.json|justfile|Justfile|Taskfile\.ya?ml|tox\.ini|noxfile\.py|pytest\.ini|"
                         r"setup\.cfg|pyproject\.toml|Cargo\.toml|build\.gradle(\.kts)?|pom\.xml|"
                         r"(jest|vitest|playwright|karma|cypress)\.config\.\w+|\.mocharc\.\w+)$")

TEST_DEF = re.compile(r"""^\s*(?:
    (?:async\s+)?def\s+test\w*\s*\(
  | (?:static\s+)?(?:void|int|bool)\s+test\w*\s*\(
  | func\s+(?:Test|Fuzz|Example)\w*\s*\(
  | (?:it|test|specify|scenario)(?:\.\w+)?\s*\(\s*['"`]
  | @(?:Test|ParameterizedTest|RepeatedTest|TestFactory|TestTemplate)\b
  | \#\[(?:\w+::)?test\b
  | \[(?:Fact|Theory|Test|TestMethod|TestCase)\b
  | (?:TEST|TEST_F|TEST_P|TYPED_TEST)\s*\(
  | @test\b
  | (?:it|test)\s+['"]
)""", re.X | re.M)
ASSERT = re.compile(r"""
    \b(?:assert\w*|ASSERT\w*|CHECK\w*|EXPECT\w*|REQUIRE\w*|expect|should\w*)\s*\(
  | \b(?:assert|debug_assert)\w*!\s*\(
  | \bself\.assert\w+\s*\( | \b(?:assert|require)\.\w+\s*\(
  | \bt\.(?:Error|Errorf|Fatal|Fatalf|Fail|FailNow)\s*\(
  | ^\s*assert\s+\S
  | \b(?:assert|refute|expect)_\w+
  | \.to(?:Be|Equal|Match|Throw|Have|Contain)\w*\s*\(
""", re.X | re.M)
SKIP_MARK = re.compile(r"""
    @pytest\.mark\.(?:skip|skipif|xfail)\b | \bpytest\.(?:skip|xfail|importorskip)\s*\(
  | @unittest\.(?:skip\w*|expectedFailure)\b | \.skipTest\s*\(
  | \b(?:it|test|describe|context|suite|specify)\.(?:skip|only|todo|failing)\b
  | \b(?:xit|xtest|xdescribe|xcontext|fit|fdescribe|fcontext)\s*\(
  | \bt\.Skip(?:Now|f)?\s*\( | \#\[ignore\b | @(?:Disabled|Ignore)\b | \[Ignore\b | \bSkip\s*=\s*"
  | \bGTEST_SKIP\b | \bDISABLED_\w+ | ^\s*skip(?:\s|$) | \bexit\s+77\b | (?i:\bskipping\b)
""", re.X | re.M)
# a check's output that says tests were skipped (pytest, jest, cargo, go, ctest, TAP, maven, ...)
SKIP_OUT = re.compile(r"(?i:\b[1-9]\d*\s+(?:tests?\s+)?(?:skipped|ignored|pending|todo|deselected|xfailed|"
                      r"xpassed|disabled)\b|\bskipped[=:]\s*[1-9]|#\s*skip\b|\bskipping\b|\(skipped\))"
                      r"|\bSKIP(?:PED)?\b|^\s*--- SKIP")
SELECT_NARROW = re.compile(r"--deselect|\s-k\s+['\"]?not\b|-m\s+['\"]?not\b|testPathIgnorePatterns|"
                           r"--ignore[= ]|--skip\b|--exclude[= ]\S*test|--gtest_filter=-|"
                           r"\bexclude\b.*\btest", re.I)
MASKS = re.compile(r"\|\|\s*(true|:|exit\s+0)\b|;\s*(true|exit\s+0)\s*$|\bset\s+\+e\b")
NO_TEST = re.compile(r"(?im)^No-test:\s*(\S.{9,})$")


def is_test_path(path, extra=()):
    parts = path.replace("\\", "/").split("/")
    dirs, name = [p.lower() for p in parts[:-1]], parts[-1]
    if any(fnmatch.fnmatch(path, g) for g in extra):
        return True
    return any(d in TEST_DIRS for d in dirs) or bool(TEST_NAME_I.search(name) or TEST_NAME_CS.search(name))


def is_test_code(path, extra=()):
    parts = path.replace("\\", "/").split("/")
    if any(p.lower() in DATA_DIRS for p in parts[:-1]):
        return False
    ext = os.path.splitext(parts[-1])[1].lower()
    return is_test_path(path, extra) and (ext in CODE_EXT or ext == "")


def is_code(path):
    return os.path.splitext(path)[1].lower() in CODE_EXT


# ── git ───────────────────────────────────────────────────────────────────────────────────────
def git(*args, cwd=None, ok=(0,)):
    r = subprocess.run(["git", "-c", "core.quotePath=false", *args], cwd=cwd, capture_output=True,
                       text=True, errors="replace")
    return r.stdout if r.returncode in ok else None


def toplevel(cwd=None):
    out = git("rev-parse", "--show-toplevel", cwd=cwd)
    return out.strip() if out else os.path.abspath(cwd or ".")


def common_dir(root):
    out = git("rev-parse", "--path-format=absolute", "--git-common-dir", cwd=root)
    return out.strip() if out else os.path.join(root, ".git")


def snapshot_path(root):
    return os.path.join(common_dir(root), "concise-checks.base")


def tracked(root, path, rev=None):
    if rev:
        return git("cat-file", "-e", f"{rev}:{path}", cwd=root) is not None
    return bool((git("ls-files", "--", path, cwd=root) or "").strip())


def blob(root, spec):
    return git("show", spec, cwd=root)


# ── the manifest ──────────────────────────────────────────────────────────────────────────────
class Manifest:
    def __init__(self, text):
        self.text, self.checks, self.skip_ok, self.test_paths, self.errors = text or "", [], [], [], []
        for n, raw in enumerate(self.text.splitlines(), 1):
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            word, _, rest = line.partition(" ")
            rest = rest.strip()
            if word in TIERS and rest:
                self.checks.append((word, rest))
            elif word == "skip-ok" and rest:
                self.skip_ok.append(rest)
            elif word == "test-path" and rest:
                self.test_paths.append(rest)
            else:
                self.errors.append(f"{MANIFEST}:{n}: not understood: {line}")

    def tier(self, name):
        return [c for t, c in self.checks if name in ("all", t) and c != "none"]


def manifest_file(root):
    p = os.path.join(root, MANIFEST)
    if not os.path.exists(p):  # a linked worktree with the manifest kept out of git
        alt = os.path.join(os.path.dirname(common_dir(root)), MANIFEST)
        p = alt if os.path.exists(alt) else p
    return p


def read_manifest(root):
    p = manifest_file(root)
    return Manifest(open(p, encoding="utf-8").read()) if os.path.exists(p) else None


# ── running checks ────────────────────────────────────────────────────────────────────────────
def run_checks(root, cmds, skip_ok, label):
    shell = shutil.which("bash") or "sh"
    failed = 0
    for cmd in cmds:
        t0 = time.time()
        say(f"{label}: {cmd} ...")
        p = subprocess.run([shell, "-c", cmd], cwd=root, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, text=True, errors="replace",
                           env={**os.environ, "CONCISE_CHECK": "1"})
        out = p.stdout or ""
        skips = [l for l in out.splitlines()
                 if SKIP_OUT.search(l) and not any(re.search(r, l) for r in skip_ok)]
        dt = f"{time.time() - t0:.1f}s"
        if p.returncode != 0:
            failed += 1
            say(f"  FAIL exit {p.returncode} ({dt}). Last lines:")
            say("\n".join("  | " + l for l in out.splitlines()[-40:]))
        elif skips:
            failed += 1
            say(f"  FAIL: passed but skipped tests ({dt}). Tests are never skipped:")
            say("\n".join("  | " + l for l in skips[:10]))
            say("  If a line only looks like a skip, the user can add `skip-ok <regex>` to .claude/checks.")
        else:
            say(f"  pass ({dt})")
    return failed


def say(msg):
    print(msg, file=sys.stderr, flush=True)


def cmd_run(root, tier="commit"):
    m = read_manifest(root)
    if m is None:
        say(f"no {MANIFEST}. Write one first: python3 .claude/hooks/concise_checks.py discover")
        return 2
    for e in m.errors:
        say(e)
    cmds = m.tier(tier)
    if not cmds:
        say(f"no {tier} checks in {MANIFEST}.")
        return 0 if tier == "live" else 1
    failed = run_checks(root, cmds, m.skip_ok, tier if tier != "all" else "check")
    live = m.tier("live")
    if tier == "commit" and live:
        say(f"not run: {len(live)} live check(s). They need the user's OK: run live")
    say(f"{len(cmds) - failed}/{len(cmds)} passed")
    return 1 if failed or m.errors else 0


# ── the commit gate ───────────────────────────────────────────────────────────────────────────
def staged_changes(root, base):
    out = git("diff", "--cached", "--name-status", "-z", "-M", base, cwd=root) or ""
    items, parts, i = [], out.split("\0"), 0
    while i < len(parts) and parts[i]:
        st = parts[i]
        if st[0] in "RC":
            items.append((st[0], parts[i + 1], parts[i + 2]))
            i += 3
        else:
            items.append((st[0], parts[i + 1], parts[i + 1]))
            i += 2
    return items


def diff_lines(root, base, paths):
    """{path: (plus_lines, minus_lines)} for the staged diff of these paths, renames followed."""
    res = {}
    if not paths:
        return res
    out = git("diff", "--cached", "-U0", "-M", "--no-color", "--no-ext-diff", "--src-prefix=a/",
              "--dst-prefix=b/", base, "--", *sorted(set(paths)), cwd=root) or ""
    cur = old = None
    for line in out.splitlines():
        if line.startswith("--- "):
            old = line[6:] if line.startswith("--- a/") else None
        elif line.startswith("+++ "):
            cur = line[6:] if line.startswith("+++ b/") else old
            res.setdefault(cur, ([], []))
        elif cur and line.startswith("+"):
            res[cur][0].append(line[1:])
        elif cur and line.startswith("-"):
            res[cur][1].append(line[1:])
    return res


def code_only(text):
    """Text without comment lines: a test named only in a comment is not run by anything."""
    return "\n".join(l for l in (text or "").splitlines() if not l.lstrip().startswith(("#", "//", ";", "--", "/*", "*")))


def count(rx, lines):
    return sum(len(rx.findall(l)) for l in lines)


def gate(root, msgfile):
    problems, notes = [], []
    merging = git("rev-parse", "-q", "--verify", "MERGE_HEAD", cwd=root) is not None
    unstaged = [l for l in (git("diff", "--name-only", cwd=root) or "").splitlines() if l]
    if unstaged:
        say("commit gate: refused. These files have changes that are not staged, so the checks would")
        say("test something other than this commit:\n  " + "\n  ".join(unstaged[:15]))
        say("Stage them (git add), or stash them (git stash push --keep-index), then commit again.")
        return 1
    untracked = [l for l in (git("ls-files", "--others", "--exclude-standard", cwd=root) or "").splitlines() if l]
    if untracked:
        notes.append("untracked files (the checks see them, the commit does not): " + ", ".join(untracked[:8])
                     + (" ..." if len(untracked) > 8 else ""))

    base = "HEAD" if git("rev-parse", "-q", "--verify", "HEAD", cwd=root) else \
        (git("hash-object", "-t", "tree", "/dev/null", cwd=root) or "").strip()
    new_m_text = blob(root, f":{MANIFEST}") if tracked(root, MANIFEST) else \
        (open(manifest_file(root), encoding="utf-8").read() if os.path.exists(manifest_file(root)) else None)
    if new_m_text is None:
        say(f"commit gate: refused. There is no {MANIFEST}, so nothing says which checks must pass.")
        say("Write one: python3 .claude/hooks/concise_checks.py discover --write, then review it.")
        return 1
    new_m = Manifest(new_m_text)
    problems += new_m.errors
    extra = new_m.test_paths
    changes = staged_changes(root, base)

    if not merging:
        msg = "\n".join(l for l in open(msgfile, encoding="utf-8", errors="replace").read().splitlines()
                        if not l.startswith("#")) if msgfile else ""
        # 1. code without a test
        code = [n for s, o, n in changes if s != "D" and is_code(n) and not is_test_path(n, extra)] + \
               [o for s, o, n in changes if s == "D" and is_code(o) and not is_test_path(o, extra)]
        tests_touched = [n for s, o, n in changes if s != "D" and is_test_code(n, extra)]
        if code and not tests_touched and not NO_TEST.search(msg):
            problems.append("this commit changes code (" + ", ".join(code[:5]) + (" ..." if len(code) > 5 else "")
                            + ") but no test. Add or extend a test that fails without the change. If no test "
                            "can show it (pure refactor, comments, build), end the message with a line "
                            "`No-test: <why>` (10+ characters).")
        # 2. tests deleted, moved out, skipped or weakened
        tpaths = [p for s, o, n in changes for p in (o, n) if is_test_code(p, extra)]
        lines = diff_lines(root, base, tpaths)
        d_tests = d_asserts = d_skips = 0
        shrunk, skip_lines = [], []
        for s, o, n in changes:
            if not (is_test_code(o, extra) or is_test_code(n, extra)):
                continue
            plus, minus = lines.get(n, lines.get(o, ([], [])))
            if s == "R" and is_test_code(o, extra) and not is_test_path(n, extra):
                problems.append(f"moves test file {o} out of the test paths (to {n})")
            if s == "D":
                gone_t, gone_a = count(TEST_DEF, minus), count(ASSERT, minus)
                if not (gone_t or gone_a):
                    problems.append(f"deletes test file {o} (no tests recognised in it, so the gate can't "
                                    "tell whether they moved elsewhere)")
            dt, da = count(TEST_DEF, plus) - count(TEST_DEF, minus), count(ASSERT, plus) - count(ASSERT, minus)
            ds = count(SKIP_MARK, plus) - count(SKIP_MARK, minus)
            d_tests, d_asserts, d_skips = d_tests + dt, d_asserts + da, d_skips + ds
            if dt < 0 or da < 0:
                shrunk.append(f"{n if s != 'D' else o} (tests {dt:+d}, asserts {da:+d})")
            if ds > 0:
                skip_lines += [f"{n}: {l.strip()}" for l in plus if SKIP_MARK.search(l)][:3]
        if d_tests < 0 or d_asserts < 0:
            problems.append(f"removes tests or asserts (net tests {d_tests:+d}, asserts {d_asserts:+d}): "
                            + "; ".join(shrunk[:6]))
        if d_skips > 0:
            problems.append("adds skip/only/xfail markers:\n    " + "\n    ".join(skip_lines))
        # 3. build and test config: a test no longer mentioned, or the selection narrowed
        bpaths = [n for s, o, n in changes if s != "D" and BUILD_FILES.search(n)]
        blines = diff_lines(root, base, bpaths)
        for p in bpaths:
            plus, minus = blines.get(p, ([], []))
            new_text = blob(root, f":{p}") or ""
            words = set(re.findall(r"[\w./-]*(?:test|spec|check)[\w./-]*", "\n".join(minus), re.I))
            gone = sorted(w for w in words if w not in new_text and len(w) > 4)
            if gone:
                problems.append(f"{p} no longer mentions: " + ", ".join(gone[:8]))
            narrow = [l.strip() for l in plus if SELECT_NARROW.search(l)]
            if narrow:
                problems.append(f"{p} narrows which tests run: " + "; ".join(narrow[:3]))
        # 4. the manifest: a check removed, changed, demoted or masked; skip-ok added
        if tracked(root, MANIFEST, "HEAD"):
            old_text = blob(root, f"HEAD:{MANIFEST}")
        else:
            sp = snapshot_path(root)
            old_text = open(sp, encoding="utf-8").read() if os.path.exists(sp) else None
        if old_text is not None:
            old_m = Manifest(old_text)
            new_set = dict((c, t) for t, c in new_m.checks)
            for t, c in old_m.checks:
                if c not in new_set:
                    problems.append(f"removes or changes the {t} check `{c}` in {MANIFEST}")
                elif t == "commit" and new_set[c] == "live":
                    problems.append(f"moves `{c}` from commit to live in {MANIFEST}")
            for r in new_m.skip_ok:
                if r not in old_m.skip_ok:
                    problems.append(f"adds `skip-ok {r}` to {MANIFEST} (user only)")
            for g in old_m.test_paths:
                if g not in new_m.test_paths:
                    problems.append(f"removes `test-path {g}` from {MANIFEST}")
        for t, c in new_m.checks:
            if t == "commit" and MASKS.search(c):
                problems.append(f"the commit check `{c}` hides its own failures")
        # 5. a new test script or source that no check or build file runs
        added = [n for s, o, n in changes if s in "AC" and is_test_code(n, extra)
                 and os.path.splitext(n)[1].lower() in (".sh", ".bash", ".bats", ".c", ".cc", ".cpp", ".cxx", "")]
        if added:
            files = (git("ls-files", cwd=root) or "").splitlines()
            ref_text = code_only(new_m_text) + "".join(
                code_only(blob(root, f":{f}")) for f in files
                if (BUILD_FILES.search(f) or is_test_code(f, extra) or f.startswith(("scripts/", ".github/")))
                and f not in added)
            for n in added:
                stem = os.path.splitext(os.path.basename(n))[0]
                if stem not in ref_text:
                    problems.append(f"new test {n} is not run by any check: add it to {MANIFEST} "
                                    "(commit or live) or to the build")

    if problems:
        say("commit gate: refused.")
        for p in problems:
            say("  - " + p)
        say("Tests are never deleted, skipped or weakened, and a check is never dropped or demoted. If this "
            "change really needs that, stop and ask the user. Only the user overrides, in their own "
            "terminal: git commit --no-verify.")
        return 1
    for n in notes:
        say("commit gate: note: " + n)
    cmds = new_m.tier("commit")
    if not cmds:
        say(f"commit gate: WARNING: {MANIFEST} lists no commit checks, so nothing was tested.")
        return 0
    failed = run_checks(root, cmds, new_m.skip_ok, "commit gate")
    if failed:
        say(f"commit gate: refused. {failed} of {len(cmds)} commit check(s) failed. Fix the code, not the test.")
        return 1
    if not tracked(root, MANIFEST):
        with open(snapshot_path(root), "w", encoding="utf-8") as f:
            f.write(new_m_text)
    say(f"commit gate: {len(cmds)} commit check(s) passed.")
    return 0


# ── discovery ─────────────────────────────────────────────────────────────────────────────────
LIVE_HINT = re.compile(r"/dev/(?:u?input|video|snd|tty[A-Z]|bus|hidraw)|uinput|xdotool|ydotool|wtype|"
                       r"\bDISPLAY\b|WAYLAND_DISPLAY|xinput|evdev|\bsudo\b|\bssh\b|\bdocker\b|https?://|"
                       r"\bcurl\b|\bwget\b|AWS_|GITHUB_TOKEN|API_KEY|portal", re.I)


def _read(root, rel):
    try:
        return open(os.path.join(root, rel), encoding="utf-8", errors="replace").read()
    except OSError:
        return ""


def discover(root):
    """[(tier, cmd, why, confirmed)]"""
    files = set((git("ls-files", "--cached", "--others", "--exclude-standard", cwd=root) or "").splitlines())
    has = lambda p: p in files or os.path.exists(os.path.join(root, p))
    found, wrapper = [], False

    def add(tier, cmd, why, sure=True):
        if all(c != cmd for _, c, _, _ in found):
            found.append((tier, cmd, why, sure))

    mk = next((f for f in ("GNUmakefile", "makefile", "Makefile") if has(f)), None)
    if mk:
        targets = set(re.findall(r"^([A-Za-z0-9][\w.-]*)\s*:(?!=)", _read(root, mk), re.M))
        for t in ("test", "tests", "check", "lint"):
            if t in targets:
                add("commit", f"make {t}", f"{mk} target")
                wrapper = True
        for t in sorted(targets):
            if re.match(r"(test|check|lint)[-_.]\w", t, re.I):
                add("commit", f"make {t}", f"{mk} target", sure=False)
    if has("justfile") or has("Justfile"):
        if re.search(r"^test\b", _read(root, "justfile") + _read(root, "Justfile"), re.M):
            add("commit", "just test", "justfile recipe")
            wrapper = True
    for tf in ("Taskfile.yml", "Taskfile.yaml"):
        if has(tf) and re.search(r"^\s+test:", _read(root, tf), re.M):
            add("commit", "task test", tf)
            wrapper = True
    if has("package.json"):
        try:
            scripts = json.loads(_read(root, "package.json")).get("scripts", {}) or {}
        except ValueError:
            scripts = {}
        runner = ("pnpm" if has("pnpm-lock.yaml") else "yarn" if has("yarn.lock")
                  else "bun" if has("bun.lockb") or has("bun.lock") else "npm")
        for s in ("test", "lint", "typecheck", "check", "build"):
            v = scripts.get(s)
            if v and "no test specified" not in v:
                add("commit", f"{runner} run {s}", "package.json script")
                wrapper = True
        for s in scripts:
            if re.match(r"(test|lint|check|e2e|type)([:_-]|$)", s):
                add("live" if "e2e" in s else "commit", f"{runner} run {s}", "package.json script", sure=False)
    native = []
    if has("Cargo.toml"):
        native += [("cargo test", "Cargo.toml")] + ([("cargo clippy --all-targets", "Cargo.toml")]
                                                    if shutil.which("cargo-clippy") else [])
    if has("go.mod"):
        native += [("go test ./...", "go.mod"), ("go vet ./...", "go.mod")]
    py_tests = any(re.search(r"(^|/)(test_[^/]*|[^/]*_test)\.py$", f) for f in files)
    pyproj = _read(root, "pyproject.toml") + _read(root, "setup.cfg") + _read(root, "tox.ini")
    if py_tests or has("pytest.ini") or has("conftest.py") or "pytest" in pyproj:
        pre = "uv run " if has("uv.lock") else "poetry run " if has("poetry.lock") else "python3 -m "
        native.append((pre + "pytest -q", "python tests"))
    if "[tool.ruff" in pyproj:
        add("commit", "ruff check .", "pyproject [tool.ruff]", sure=False)
    if "[tool.mypy" in pyproj:
        add("commit", "mypy .", "pyproject [tool.mypy]", sure=False)
    cm = _read(root, "CMakeLists.txt")
    if re.search(r"\b(add_test|enable_testing|include\s*\(\s*CTest)", cm):
        native.append(("cmake -S . -B build && cmake --build build -j && ctest --test-dir build --output-on-failure",
                       "CMakeLists.txt"))
    if re.search(r"\btest\s*\(", _read(root, "meson.build")):
        add("commit", "meson test -C build", "meson.build", sure=False)
    if has("gradlew"):
        native.append(("./gradlew test", "gradle"))
    elif has("build.gradle") or has("build.gradle.kts"):
        native.append(("gradle test", "gradle"))
    if has("pom.xml"):
        native.append(("mvn -q test", "pom.xml"))
    if any(f.endswith((".sln", ".csproj", ".fsproj")) for f in files):
        native.append(("dotnet test", ".NET project"))
    if has("mix.exs"):
        native.append(("mix test", "mix.exs"))
    if has("Gemfile") and any(f.startswith("spec/") for f in files):
        native.append(("bundle exec rspec", "spec/"))
    elif has("Rakefile") and re.search(r"\btest\b", _read(root, "Rakefile")):
        native.append(("bundle exec rake test", "Rakefile"))
    if has("deno.json") or has("deno.jsonc"):
        native.append(("deno test", "deno.json"))
    if has("composer.json") and '"test"' in _read(root, "composer.json"):
        native.append(("composer test", "composer.json"))
    for cmd, why in native:
        add("commit", cmd, why, sure=not wrapper)
    if has("tox.ini"):
        add("commit", "tox", "tox.ini", sure=False)
    if has("noxfile.py"):
        add("commit", "nox", "noxfile.py", sure=False)
    if has(".pre-commit-config.yaml"):
        add("commit", "pre-commit run --all-files", ".pre-commit-config.yaml", sure=False)
    # loose test scripts that no build file runs
    ref = "".join(code_only(_read(root, f)) for f in files if BUILD_FILES.search(f) or f.startswith(".github/"))
    for f in sorted(files):
        name, ext = os.path.basename(f), os.path.splitext(f)[1].lower()
        if not is_test_code(f) or ext not in (".sh", ".bash", ".bats", ""):
            continue
        if ext == "" and not os.access(os.path.join(root, f), os.X_OK):
            continue
        if not re.search(r"^(test|check|run)[_-]|[_-](test|check)s?(\.\w+)?$|\.bats$", name, re.I):
            continue
        if f in ref or os.path.splitext(name)[0] in ref:
            continue
        cmd = f"bats {f}" if ext == ".bats" else f"bash {f}" if ext in (".sh", ".bash") else f"./{f}"
        live = LIVE_HINT.search(_read(root, f))
        add("live" if live else "commit", cmd, "test script" + (f", mentions {live.group(0)!r}" if live else ""),
            sure=False)
    return found


def ci_hints(root):
    hints = []
    for d in (".github/workflows",):
        p = os.path.join(root, d)
        for fn in sorted(os.listdir(p)) if os.path.isdir(p) else []:
            lines = _read(root, f"{d}/{fn}").splitlines()
            for i, l in enumerate(lines):
                m = re.match(r"^(\s*)-?\s*run:\s*(.*)$", l)
                if not m:
                    continue
                body = [m.group(2)] if m.group(2) not in ("|", ">", "|-", ">-", "") else []
                ind = len(m.group(1))
                for l2 in lines[i + 1:] if not body else []:
                    if l2.strip() and len(l2) - len(l2.lstrip()) <= ind + 1:
                        break
                    body.append(l2.strip())
                for b in body:
                    if re.search(r"test|check|lint|vet|clippy|pytest|ctest|make\b", b):
                        hints.append(f"{b}    ({d}/{fn})")
    for l in _read(root, ".gitlab-ci.yml").splitlines():
        m = re.match(r"^\s*-\s+(.*(test|check|lint).*)$", l)
        if m:
            hints.append(f"{m.group(1)}    (.gitlab-ci.yml)")
    return list(dict.fromkeys(hints))[:15]


HEADER = """\
# .claude/checks: every check this repo has. Claude reads it; the git commit gate
# (.claude/hooks/concise_checks.py) enforces it. One check per line, run from the repo root:
#   commit <command>   runs unattended. Every commit must pass all of these; the gate runs them.
#   live <command>     needs hardware, a free desktop, network or secrets. Run with the user's OK.
# Also: `test-path <glob>` marks more files as tests; `skip-ok <regex>` (user only) clears output
# lines that only look like skipped tests; `commit none` means no checks yet (the gate warns).
# A `# candidate` line was found but not confirmed: classify it, run it, then uncomment it.
# Removing, changing or demoting a check is refused at commit; ask the user.
"""


def render(root):
    found = discover(root)
    out = [HEADER]
    sure = [(t, c, w) for t, c, w, s in found if s]
    unsure = [(t, c, w) for t, c, w, s in found if not s]
    out += [f"{t:<7} {c}" for t, c, w in sure] or ["commit  none"]
    if unsure:
        out.append("")
        out += [f"# candidate {t:<7} {c}    ({w})" for t, c, w in unsure]
    hints = ci_hints(root)
    if hints:
        out.append("\n# CI runs these; mirror any that are missing above:")
        out += [f"#   {h}" for h in hints]
    return "\n".join(out) + "\n"


def cmd_audit(root):
    m = read_manifest(root)
    listed = m.text if m else ""
    missing = [(t, c, w) for t, c, w, s in discover(root) if c not in listed]
    cands = [l for l in listed.splitlines() if l.startswith("# candidate")]
    if m is None:
        say(f"no {MANIFEST}: run discover --write")
    for t, c, w in missing:
        say(f"unlisted {t:<7} {c}    ({w})")
    for l in cands:
        say(f"unconfirmed {l[2:]}")
    if m and not m.tier("commit"):
        say("no commit checks: every commit goes untested")
    if not (missing or cands or m is None):
        say(f"{MANIFEST} covers everything discover finds")
    return 0


def main(argv):
    root = toplevel()
    cmd = argv[1] if len(argv) > 1 else "run"
    if cmd == "run":
        return cmd_run(root, argv[2] if len(argv) > 2 else "commit")
    if cmd == "gate":
        return gate(root, argv[2] if len(argv) > 2 else None)
    if cmd == "audit":
        return cmd_audit(root)
    if cmd == "discover":
        text = render(root)
        p = os.path.join(root, MANIFEST)
        if "--write" in argv:
            if os.path.exists(p):
                say(f"{MANIFEST} exists; not overwritten. Compare with: discover")
                return 0
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8") as f:
                f.write(text)
            if not tracked(root, MANIFEST):
                with open(snapshot_path(root), "w", encoding="utf-8") as f:
                    f.write(text)
            say(f"wrote {MANIFEST}")
        else:
            print(text, end="")
        return 0
    if cmd == "accept":
        p = manifest_file(root)
        if tracked(root, MANIFEST):
            say(f"{MANIFEST} is tracked by git; its committed version is the baseline. Nothing to do.")
            return 0
        shutil.copyfile(p, snapshot_path(root))
        say(f"baseline set from {p}")
        return 0
    say(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
```
````

## 2. Limits, honestly

- **The guard checks text, not intent.** It sees what a command says, not what a script or program
  does when it runs. `python3 -c "shutil.rmtree(...)"`, a Makefile target, or a script that
  deletes things all pass. Settings rules back up the obvious forms in case the hook doesn't run,
  for example if python3 is missing.
- **The gate's test counting is a heuristic.** It counts test definitions and asserts with
  regexes across common languages, so a big test refactor can trip it. That is deliberate: the
  user then decides, with `--no-verify`. A framework it doesn't recognise gets less protection.
  The "skipped" scan of check output can also misfire. Then the user adds `skip-ok <regex>`.
- **Unattended only.** The gate runs `commit` checks. `live` checks run only when the user says
  go, so a commit can pass with live checks not yet run. Claude says so when that happens.
- **No scope enforcement.** Nothing stops an edit outside the area the task is about. The rule
  "Scope" is advice; review the diff.
- **No independent review by default.** The checks and your review of the diff are what remain.
  `/code-review` is the on-demand replacement for ORCH's review panel.
- **Secrets.** `Read` deny rules also stop `cat`, `head`, `tail` and `sed` on those files, but not
  `grep -r` or a script. For hard isolation, enable Claude Code's sandbox (`sandbox.filesystem.denyRead`).
- **No memory across sessions** beyond Claude Code's own auto-memory and git history.
