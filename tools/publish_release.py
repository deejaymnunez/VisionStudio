"""Signs the update notice and publishes a GitHub release that installed copies of Vision Studio update to.
Run by the build workflow only when a person asks for a release. Needs the signing key in the VS_UPDATE_KEY environment
variable (a secret: 64 hex characters, never kept in the repository) and the gh command with GH_TOKEN.
Makes latest.json (what the program reads), latest.json.sig (its signature) and uploads them with the installer."""
import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import release_info  # noqa: E402


def make_notice(info, installer_path, repo, notes):
    data = open(installer_path, "rb").read()
    file_name = "VisionStudioSetup.exe"
    return {"version": info["version"], "build": info["build"],
            "url": f"https://github.com/{repo}/releases/download/{info['tag']}/{file_name}",
            "file": file_name, "sha256": hashlib.sha256(data).hexdigest(), "size": len(data), "notes": notes.strip()[:1000]}


def sign(notice, seed_hex):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    body = json.dumps(notice, sort_keys=True).encode()
    key = Ed25519PrivateKey.from_private_bytes(bytes.fromhex(seed_hex.strip()))
    return body, key.sign(body).hex()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--installer", required=True)
    ap.add_argument("--repo", required=True)
    ap.add_argument("--notes", default=os.environ.get("RELEASE_NOTES", ""))
    ap.add_argument("--dry-run", action="store_true", help="make the files and print them, publish nothing")
    args = ap.parse_args()
    seed = os.environ.get("VS_UPDATE_KEY", "")
    if len(seed.strip()) != 64:
        sys.exit("The signing key (VS_UPDATE_KEY) is missing, so nothing was published.")
    info = release_info.read()
    notice = make_notice(info, args.installer, args.repo, args.notes)
    body, signature = sign(notice, seed)
    folder = tempfile.mkdtemp()
    notice_path, sig_path = os.path.join(folder, "latest.json"), os.path.join(folder, "latest.json.sig")
    open(notice_path, "wb").write(body)
    open(sig_path, "w").write(signature)
    print(body.decode())
    if args.dry_run:
        return
    exists = subprocess.run(["gh", "release", "view", info["tag"], "--repo", args.repo], capture_output=True)
    if exists.returncode == 0:
        sys.exit(f"The release {info['tag']} already exists. Raise APP_VERSION or BUILD_NUMBER first; nothing was changed.")
    title = f"Vision Studio {info['version']}" + (f" build {info['build']}" if info["build"] else "")
    subprocess.run(["gh", "release", "create", info["tag"], "--repo", args.repo, "--title", title,
                    "--notes", args.notes or title, args.installer, notice_path, sig_path], check=True)
    print(f"Published {info['tag']}.")


if __name__ == "__main__":
    main()
