"""Reconstruct the phone and server from pinned public source plus the reviewed overlay."""

import argparse, os, re, shutil, subprocess, tempfile, hashlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LAYER = ROOT / "src/recording"
BASE = "2c5e3ad1b390f7ccf8f160a5905754a1102b10e1"
PHONE = "ce46b005ab2be6b1c7a862c297a2b5ead0e4f450"


def checkout(parent, ref):
    dest = parent / ref
    subprocess.run(["git", "init", "-q", str(dest)], check=True)

    def git(*args):
        return subprocess.check_output(["git", "-C", str(dest), *args], text=True).strip()

    git("fetch", "-q", "--depth=1", "https://github.com/suyiiyii/alldayrec.git", ref)
    if git("rev-parse", "FETCH_HEAD") != ref:
        raise ValueError("Unexpected upstream")
    git("checkout", "-q", "--detach", ref)
    return dest


def assemble(dest, base, phone, origin, device, bundle):
    if dest.exists() or dest.is_relative_to(ROOT):
        raise ValueError("Use a new directory outside the source checkout")
    if not re.fullmatch(r"https://[A-Za-z0-9.-]+(?::[0-9]{1,5})?", origin):
        raise ValueError("Expected an HTTPS origin without path or credentials")
    if not re.fullmatch(r"[A-Za-z0-9._-]{2,64}", device):
        raise ValueError("Invalid device")
    if not re.fullmatch(r"[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+", bundle):
        raise ValueError("Invalid bundle")
    dest.mkdir(mode=0o700, parents=True)
    for n in ("server", "web", "app"):
        src = phone if n == "app" else base
        shutil.copytree(
            src / n,
            dest / n,
            ignore=shutil.ignore_patterns(
                "node_modules", "build", ".git", ".dart_tool", "*.local.xcconfig", "__pycache__"
            ),
        )
    shutil.copytree(phone / "fixtures", dest / "fixtures")
    # Product vocabulary differs from the unmodified upstream UI fixtures.
    ledger = dest / "fixtures/sync-ledger.json"
    ledger.write_text(ledger.read_text().replace("录音豆", "贾维斯").replace("豆子", "贾维斯"))
    for n in ("LICENSE", "THIRD_PARTY_NOTICES.md", "README.md", "README.en.md"):
        shutil.copyfile(base / n, dest / n)
    for f in LAYER.rglob("*"):
        if not f.is_file():
            continue
        target = dest / f.relative_to(LAYER)
        target.parent.mkdir(parents=True, exist_ok=True)
        s = (
            f.read_text()
            .replace("https://jarvis.example.invalid", origin)
            .replace("D3200-XXXX", device)
            .replace("org.example.jarvis", bundle)
        )
        target.write_text(s)
    # AllDayRec serves flat /assets/{name} paths and marks them immutable.
    index = dest / "web/index.html"
    html = index.read_text()
    assets = dest / "web/public/assets"
    assets.mkdir(parents=True, exist_ok=True)
    for path in (dest / "web/public/jarvis").iterdir():
        tag = hashlib.sha256(path.read_bytes()).hexdigest()[:16]
        name = f"jv-{path.stem}-{tag}{path.suffix}"
        html = html.replace("/jarvis/" + path.name, "/assets/" + name)
        path.rename(assets / name)
    if "/jarvis/" in html:
        raise ValueError("Unresolved Web module")
    index.write_text(html)
    (dest / "server/alldayrec/COMMIT").write_text(BASE[:7] + "\n")
    (dest / "app/ios/Flutter/Signing.local.xcconfig").write_text(
        "LR_BUNDLE_ID = " + bundle + "\nLR_TEST_ID =\n"
    )


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as work:
        base = checkout(Path(work), BASE)
        phone = checkout(Path(work), PHONE)
        assemble(
            args.destination.expanduser().resolve(),
            base,
            phone,
            os.getenv("JARVIS_ORIGIN", "https://jarvis.example.invalid"),
            os.getenv("JARVIS_DEVICE", "D3200-XXXX"),
            os.getenv("JARVIS_BUNDLE", "org.example.jarvis"),
        )
    print("Assembly ready. Configure signing and credentials outside this repository.")
