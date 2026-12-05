"""Find every session on this Mac (all Claude accounts, live and archived Codex)
and keep only sessions that belong to the Wrapped company.

The company is WRAPPED_COMPANY when set, else the company this HQ session is
bound to (core/scripts/hq-session.sh get company_slug), else activeCompany or
companySlug in <hq-root>/.hq/config.json. With none of those the scripts stop.
The year is WRAPPED_YEAR when set, else the current year."""
import collections, datetime as dt, glob, json, os, re, subprocess, sys

HOME = os.path.expanduser("~")
COMP = re.compile(r"companies/([a-z0-9][a-z0-9-]+)/")
SLUG = re.compile(r"^[a-z0-9][a-z0-9-]*$")
STATS = collections.Counter()
YEAR = int(os.environ.get("WRAPPED_YEAR") or dt.date.today().year)


def _is_root(path):
    return bool(path) and os.path.exists(os.path.join(path, "companies", "manifest.yaml"))


def _hq_root():
    """HQ root: HQ_ROOT, else the first parent of this script or of the cwd that holds companies/manifest.yaml."""
    if _is_root(os.environ.get("HQ_ROOT")):
        return os.environ["HQ_ROOT"]
    for start in (os.path.dirname(os.path.abspath(__file__)), os.getcwd()):
        root = start
        for _ in range(8):
            if _is_root(root):
                return root
            parent = os.path.dirname(root)
            if parent == root:
                break
            root = parent
    return None


def _session_company(root):
    """company_slug bound to this HQ session, or None."""
    script = os.path.join(root, "core", "scripts", "hq-session.sh")
    if not os.path.exists(script):
        return None
    try:
        r = subprocess.run(["bash", script, "get", "company_slug"], cwd=root, capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return None
    slug = (r.stdout or "").strip().splitlines()[-1].strip() if r.returncode == 0 and (r.stdout or "").strip() else ""
    return slug or None


def _config_company(root):
    """activeCompany (or companySlug) from <hq-root>/.hq/config.json, or None."""
    try:
        cfg = json.load(open(os.path.join(root, ".hq", "config.json")))
    except (OSError, ValueError):
        return None
    for key in ("activeCompany", "companySlug"):
        v = cfg.get(key) if isinstance(cfg, dict) else None
        if isinstance(v, str) and v.strip():
            return v.strip()
    return None


def resolve_company():
    slug = os.environ.get("WRAPPED_COMPANY", "").strip()
    root = _hq_root()
    if not slug and root:
        slug = _session_company(root) or _config_company(root) or ""
    if slug == "personal":
        slug = ""
    if not slug or not SLUG.match(slug):
        sys.exit("hq-wrapped: no company. Bind the session first (bash core/scripts/hq-session.sh set company_slug <company>) "
                 "or set WRAPPED_COMPANY=<company>.")
    return slug


COMPANY = resolve_company()


def _company_names():
    """slug -> display name, from companies/manifest.yaml (no yaml dependency)."""
    root = _hq_root()
    out = {}
    if not root:
        return out
    slug = None
    for line in open(os.path.join(root, "companies", "manifest.yaml"), errors="ignore"):
        m = re.match(r"^  ([a-z0-9][a-z0-9-]*):\s*$", line)
        if m:
            slug = m.group(1); out[slug] = slug; continue
        m = re.match(r"^    name:\s*['\"]?(.+?)['\"]?\s*$", line)
        if m and slug:
            out[slug] = m.group(1)
    return out


NAMES = _company_names()
# Words that name another company. Short slugs and slugs that are ordinary English
# words (from the system dictionary) only count in path form, so everyday prose is
# not dropped. Add more path-only words with WRAPPED_COMMON_WORDS=word1,word2.
def _dictionary():
    try:
        return {l.strip().lower() for l in open("/usr/share/dict/words", errors="ignore")}
    except OSError:
        return set()


COMMON = {"personal"} | _dictionary() | {w.strip().lower() for w in os.environ.get("WRAPPED_COMMON_WORDS", "").split(",") if w.strip()}
_other = set()
for s, n in NAMES.items():
    if s == COMPANY:
        continue
    if s not in COMMON and len(s) >= 5 and not s.startswith(("zz-", "test")):
        _other.add(re.escape(s))
    if n and len(n) >= 5 and n.lower() not in COMMON and n.lower() != COMPANY and n.lower() != NAMES.get(COMPANY, "").lower():
        _other.add(re.escape(n))
OTHER_WORDS = re.compile(r"\b(" + "|".join(sorted(_other, key=len, reverse=True)) + r")\b", re.I) if _other else None


# Codex threads written by the harness itself (approval reviewers, history handoffs), not by the person.
SYSTEM_MARKERS = (">>> APPROVAL REQUEST START", "PARENT TURN PERMISSION CONTEXT", "The following is the Codex agent history",
                  ">>> TRANSCRIPT START", "The Codex agent has requested the following action")
LINE_PREFIXES = (">>>", "Review the code changes against the base branch", "Review the current code changes", "The active permission profile", "Planned action JSON",
                 "Assess the exact planned action")


def is_system_text(s):
    """A user-role message that the harness wrote, not the person."""
    s = s.lstrip()
    return s.startswith(LINE_PREFIXES) or any(m in s[:300] for m in SYSTEM_MARKERS)


def mentions_other_company(text):
    """True if text names another company (path form or a distinctive name)."""
    for m in COMP.finditer(text):
        if m.group(1) != COMPANY:
            return True
    return bool(OTHER_WORDS and OTHER_WORDS.search(text))


def claude_roots():
    """Every Claude Code config dir on this Mac: ~/.claude, ~/.claude-*, ~/.config/claude*, CLAUDE_CONFIG_DIR, WRAPPED_CLAUDE_DIRS."""
    cands = [HOME + "/.claude"] + glob.glob(HOME + "/.claude-*") + glob.glob(HOME + "/.config/claude*")
    for env in ("CLAUDE_CONFIG_DIR", "WRAPPED_CLAUDE_DIRS"):
        cands += [p for p in os.environ.get(env, "").split(":") if p]
    seen, out = set(), []
    for c in cands:
        if os.path.isdir(os.path.join(c, "projects")):
            r = os.path.realpath(c)
            if r not in seen:
                seen.add(r); out.append(c)
    return out


def codex_roots():
    cands = [HOME + "/.codex"] + glob.glob(HOME + "/.codex-*") + [p for p in os.environ.get("CODEX_HOME", "").split(":") if p]
    seen, out = set(), []
    for c in cands:
        if os.path.isdir(c):
            r = os.path.realpath(c)
            if r not in seen:
                seen.add(r); out.append(c)
    return out


def open_lines(path):
    """Iterate text lines of a .jsonl or .jsonl.zst file."""
    if path.endswith(".zst"):
        try:
            out = subprocess.run(["zstd", "-dc", path], capture_output=True, timeout=120).stdout
        except (OSError, subprocess.SubprocessError):
            STATS["zst_unreadable"] += 1
            return iter(())
        return iter(out.decode("utf-8", "ignore").splitlines())
    return open(path, errors="ignore")


def _classify(cwds, text):
    """Return the company a session belongs to, or None for general work."""
    for cwd in cwds:
        m = re.search(r"/companies/([a-z0-9][a-z0-9-]+)", cwd or "")
        if m:
            return m.group(1)
    counts = collections.Counter(COMP.findall(text))
    if counts:
        top, n = counts.most_common(1)[0]
        if top != COMPANY and n > 2 * counts.get(COMPANY, 0):
            return top
    return None


def _keep(path, cwds, text, kind):
    co = _classify(cwds, text)
    keep = co in (None, COMPANY)
    STATS[f"{kind}_{'kept' if keep else 'other_company'}"] += 1
    return keep


def claude_project_dirs():
    """Project folders across every Claude account (deduped by folder name + session files)."""
    out = []
    for root in claude_roots():
        out += sorted(glob.glob(os.path.join(root, "projects", "*")))
    return out


_seen_ids = set()


def claude_files(d):
    """Session files in one project folder that belong to the Wrapped company. Skips duplicates across accounts."""
    out = []
    for p in sorted(glob.glob(d + "/*.jsonl")):
        sid = os.path.basename(p)
        if sid in _seen_ids:
            continue
        _seen_ids.add(sid)
        cwds, chunks = set(), []
        for i, line in enumerate(open(p, errors="ignore")):
            if '"cwd"' in line:
                m = re.search(r'"cwd":"([^"]*)"', line)
                if m: cwds.add(m.group(1))
            if i < 400:
                chunks.append(line[:4000])
        if _keep(p, cwds, "".join(chunks), "claude"):
            out.append(p)
    return out


def codex_files():
    """Live and archived Codex sessions (.jsonl and .jsonl.zst) that belong to the Wrapped company."""
    files = []
    for root in codex_roots():
        files += glob.glob(os.path.join(root, "sessions", "**", "*.jsonl"), recursive=True)
        files += glob.glob(os.path.join(root, "sessions", "**", "*.jsonl.zst"), recursive=True)
        files += glob.glob(os.path.join(root, "archived_sessions", "*.jsonl"))
        files += glob.glob(os.path.join(root, "archived_sessions", "*.jsonl.zst"))
    seen, out = set(), []
    for p in sorted(files):
        key = os.path.basename(p).replace(".zst", "")
        if key in seen:
            continue
        seen.add(key)
        cwds, chunks = set(), []
        for i, line in enumerate(open_lines(p)):
            if i == 0 and '"session_meta"' in line:
                try:
                    meta = json.loads(line).get("payload") or {}
                    cwds.add(meta.get("cwd") or "")
                    if meta.get("thread_source") == "automation" or meta.get("source") == "exec":
                        cwds.add("__automation__")
                except Exception: pass
            if i < 400:
                chunks.append(line[:4000])
            else:
                break
        body = "".join(chunks)
        if any(m in body for m in SYSTEM_MARKERS):
            cwds.add("__automation__")
        if "__automation__" in cwds:
            STATS["codex_automation_skipped"] += 1
            continue
        if _keep(p, cwds, "".join(chunks), "codex"):
            out.append(p)
    return out


def report():
    return dict(company=COMPANY, claude_accounts=claude_roots(), codex_homes=codex_roots(), **STATS)
