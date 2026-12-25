#!/usr/bin/env python3
"""Build a non-installable rootless Minis DEB for static inspection only.

The formal combined release is blocked until the independent Helper and its
signing and deployment evidence are verified. An App receipt alone is not enough.
"""
from __future__ import annotations
import argparse, hashlib, json, os, re, shutil, stat, subprocess, sys, tempfile
from pathlib import Path

if __package__:
    from .minis_bundle_contract import validate_app
else:
    from minis_bundle_contract import validate_app

PACKAGE = "com.openminis.minis"
QA_PACKAGE = PACKAGE + ".static-qa"
QA_STATUS = "UNSIGNED_STATIC_QA_ONLY"
TREE_VERSION = "minis-app-tree-v2"

def fail(message: str) -> None:
    raise SystemExit("BLOCKED: " + message)

def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()

def checked_path(value: str) -> Path:
    path = Path(value)
    if any(p.is_symlink() for p in (path, *path.parents)):
        fail(f"symlink in path: {path}")
    return path.resolve()

def copy_regular(src, dst):
    if not stat.S_ISREG(os.lstat(src).st_mode):
        fail(f"unsupported app entry: {src}")
    return shutil.copy2(src, dst, follow_symlinks=False)

def app_tree(app: Path) -> dict:
    """Read the signer's input or the private staged copy, never follow links."""
    files, directories = [], []

    def visit(item: Path) -> None:
        info = item.lstat()
        entry = {"path": item.relative_to(app).as_posix(), "mode": stat.S_IMODE(info.st_mode)}
        if stat.S_ISDIR(info.st_mode):
            directories.append(entry)
            for child in item.iterdir():
                visit(child)
        elif stat.S_ISREG(info.st_mode):
            files.append({**entry, "bytes": info.st_size, "sha256": sha256(item)})
        else:
            fail(f"symlink or unsupported app entry: {entry['path']}")

    visit(app)
    for entries in (files, directories):
        entries.sort(key=lambda entry: entry["path"])
    tree = {"app_tree_hash_version": TREE_VERSION, "directories": directories, "files": files}
    encoded = json.dumps(tree, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")
    return {**tree, "app_tree_sha256": hashlib.sha256(encoded).hexdigest()}

def sizes(tree: dict, manifest_bytes: int) -> dict:
    groups = {}
    for item in tree["files"]:
        path = item["path"]
        if path.startswith("PlugIns/"):
            group = "/".join(path.split("/", 2)[:2])
        elif path.startswith("Frameworks/"):
            group = "Frameworks"
        else:
            group = "Minis" if path == "Minis" else "other"
        groups[group] = groups.get(group, 0) + item["bytes"]
    app_bytes = sum(groups.values())
    largest = sorted(tree["files"], key=lambda item: -item["bytes"])[:10]
    return {"app_bytes": app_bytes, "manifest_bytes": manifest_bytes,
            "payload_bytes": app_bytes + manifest_bytes, "app_breakdown_bytes": groups,
            "largest_app_files": [{"path": f["path"], "bytes": f["bytes"]} for f in largest]}

def write_qa_control(control: Path, version: str, installed_kib: int) -> None:
    control.mkdir()
    control_text = f"""Package: {QA_PACKAGE}
Version: {version}
Section: Applications
Priority: optional
Architecture: iphoneos-arm64e
Installed-Size: {installed_kib}
Maintainer: OpenMinis direct-source rebuild
Description: {QA_STATUS} - static inspection only; installation blocked
"""
    (control / "control").write_text(control_text)
    script = control / "preinst"
    script.write_text(f"#!/bin/sh\necho '{QA_STATUS}: installation blocked' >&2\nexit 1\n")
    script.chmod(0o755)

def build(args: argparse.Namespace) -> None:
    app = checked_path(args.app)
    if not app.is_dir() or app.name != "Minis.app":
        fail("expected a real Minis.app directory")
    if args.print_app_digest:
        if args.output or args.version or args.max_deb_bytes is not None:
            fail("digest mode does not build a package")
        tree = app_tree(app)
        validate_app(app)
        print(json.dumps({k: tree[k] for k in ("app_tree_hash_version", "app_tree_sha256")}))
        return
    if not args.output:
        fail("--output is required for packaging")
    if args.max_deb_bytes is not None and args.max_deb_bytes <= 0:
        fail("--max-deb-bytes must be positive")
    if not args.unsigned_qa:
        fail("formal combined DEB is disabled: verified independent Helper and deployment evidence are not available; --unsigned-qa is static inspection only")
    out = checked_path(args.output)
    if out == app or app in out.parents:
        fail("output must be outside the input app tree")
    if out.exists():
        fail(f"refusing to overwrite existing output: {out}")
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="minis-deb-", dir=out.parent) as temp:
        data_root = Path(temp) / "data"
        payload = data_root / "Applications" / "Minis.app"
        # Preserve links without following them, then reject them before reading plists.
        shutil.copytree(app, payload, symlinks=True, copy_function=copy_regular)
        tree = app_tree(payload)
        meta = validate_app(payload)
        version = args.version or f"{meta['version']}.1"
        if not re.fullmatch(r"[0-9][0-9A-Za-z.+~:-]{0,63}", version):
            fail("invalid Debian version")
        identity = {"package": QA_PACKAGE, "version": version, "status": QA_STATUS,
                    "signature_verified": False, "device_install_allowed": False,
                    "device_runtime": "NOT_RUN", "root_access": "NOT_GRANTED",
                    "helper": "NOT_INCLUDED", "app_tree_hash_version": TREE_VERSION, "app_tree_sha256": tree["app_tree_sha256"]}
        manifest = {**identity, **tree, "install_root": "/Applications/Minis.app", "app": meta}
        doc = data_root / "usr" / "share" / "doc" / PACKAGE
        doc.mkdir(parents=True)
        manifest_path = doc / "BUILD-MANIFEST.json"
        manifest_path.write_text(json.dumps(manifest, separators=(",", ":")) + "\n", encoding="utf-8")
        report = sizes(tree, manifest_path.stat().st_size)
        # Count the data archive root and directories; round each regular file separately.
        installed = 1 + sum(1 if p.is_dir() else (p.stat().st_size + 1023) // 1024 for p in data_root.rglob("*"))
        write_qa_control(data_root / "DEBIAN", version, installed)
        candidate = Path(temp) / "candidate.deb"
        subprocess.run(["dpkg-deb", "--build", "--root-owner-group", "-Z", "xz", str(data_root), str(candidate)],
                       check=True, stdout=sys.stderr)
        size = candidate.stat().st_size
        if args.max_deb_bytes is not None and size > args.max_deb_bytes:
            fail(f"deb exceeds --max-deb-bytes: {size} > {args.max_deb_bytes}")
        result = json.dumps({**identity, **report, "installed_size_kib": installed, "deb": str(out),
                             "sha256": sha256(candidate), "bytes": size, "deb_bytes": size,
                             "max_deb_bytes": args.max_deb_bytes})
        os.link(candidate, out)  # Atomic publication without replacing a concurrently created file.
    print(result)

def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--app", required=True)
    p.add_argument("--output")
    p.add_argument("--version")
    p.add_argument("--max-deb-bytes", type=int, help="publish only if the final DEB fits this byte budget")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--receipt", help="legacy release option; formal output is currently blocked")
    mode.add_argument("--unsigned-qa", action="store_true", help="create a clearly non-installable QA DEB")
    mode.add_argument("--print-app-digest", action="store_true", help="print only the signer's app tree digest fields")
    try:
        build(p.parse_args())
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        fail(str(exc))

if __name__ == "__main__":
    main()
