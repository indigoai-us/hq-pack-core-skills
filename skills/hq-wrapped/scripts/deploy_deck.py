"""Scan a built Wrapped deck and deploy it only when the scan is clean.

Usage: python3 -I deploy_deck.py <deck folder> <app name> <company>

1. Copies the deck folder to a private staging folder, so the files that are
   deployed are exactly the files that were scanned.
2. Refuses any file type the scanner cannot read (anything other than text
   files, fonts and images).
3. Runs the scan_deck.py checks on the copy. Any hit stops here: nothing is
   deployed, and only the rule and line number are printed.
4. Deploys the copy, company-gated, with the project-summary deploy script.

Exits 0 when deployed, 1 when the scan found something (not deployed), 2 when
the input is wrong or a step could not run, or the deploy script's own exit
code when the deploy itself fails."""
import os, re, shutil, subprocess, sys, tempfile

sys.dont_write_bytecode = True  # keep the installed pack free of __pycache__
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import scan_deck  # noqa: E402
import sources  # noqa: E402

BINARY_OK = (".woff2", ".woff", ".ttf", ".otf", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico")
APP = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}$")
DEPLOY = os.path.join(".claude", "skills", "project-summary", "scripts", "deploy-summary.sh")


def fail(msg, code=2):
    print(f"deploy_deck: {msg}", file=sys.stderr)
    return code


def unscannable(folder):
    bad = []
    for d, _, names in os.walk(folder):
        for n in names:
            low = n.lower()
            if not low.endswith(scan_deck.TEXT_EXT + BINARY_OK) or low.startswith("."):
                bad.append(os.path.relpath(os.path.join(d, n), folder))
    return sorted(bad)


def main(argv):
    if len(argv) != 4:
        return fail("usage: deploy_deck.py <deck folder> <app name> <company>")
    deck, app, company = argv[1], argv[2], argv[3]
    if not os.path.isdir(deck) or not os.path.isfile(os.path.join(deck, "index.html")):
        return fail(f"{deck} is not a deck folder with an index.html")
    if not APP.match(app):
        return fail("app name must be lowercase letters, digits and dashes")
    if company not in sources.MANIFEST:
        return fail(f"company {company!r} is not in companies/manifest.yaml")
    root = sources.ROOT
    script = os.path.join(root or "", DEPLOY)
    if not root or not os.path.isfile(script):
        return fail(f"cannot find {DEPLOY} under the HQ root")

    stage = tempfile.mkdtemp(prefix="hq-wrapped-deploy-")
    os.chmod(stage, 0o700)
    try:
        copy = os.path.join(stage, os.path.basename(os.path.normpath(deck)))
        shutil.copytree(deck, copy, symlinks=False)
        bad = unscannable(copy)
        if bad:
            for b in bad:
                print(f"{b}: file type the scan cannot check")
            print(f"deploy_deck: NOT DEPLOYED, {len(bad)} file(s) the scan cannot check. Remove them and try again.")
            return 1
        code = scan_deck.main(["scan_deck.py", copy])
        if code != 0:
            print("deploy_deck: NOT DEPLOYED, the deck scan did not pass.")
            return 1 if code == 1 else 2
        r = subprocess.run(["bash", script, copy, app, company], cwd=root)
        return r.returncode
    finally:
        shutil.rmtree(stage, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
