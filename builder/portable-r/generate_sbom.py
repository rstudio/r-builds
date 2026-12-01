#!/usr/bin/env python3
"""Generate a CycloneDX 1.5 SBOM for a portable R installation.

Reads the delocate manifest (written by delocate_r.py) to map bundled libraries
back to their source system packages (RPM or APK), and produces a CycloneDX
SBOM at lib/R/sbom.cdx.json.

Libraries built from source in the Docker image (overwriting files owned by a
system package) are listed in SOURCE_BUILT_MANIFEST. Those entries take
priority over the package manager, which only knows who owns a path, not
whether the file still matches the package.

Uses only Python stdlib -- no external SBOM tools needed.

Usage: generate_sbom.py <r-install-path> <r-version> <os-identifier>
"""
from __future__ import annotations

import json
import os
import platform
import re
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

# Written by the Dockerfile for each library built from source. Format:
#   {"<name>": {"version": "...", "download_url": "...", "files": ["/usr/lib64/..."]}}
SOURCE_BUILT_MANIFEST = "/usr/share/r-builds/source-built.json"


def detect_pkg_manager() -> str:
    """Detect whether to use rpm or apk."""
    for cmd in ("rpm", "apk"):
        if subprocess.run(
            ["which", cmd], capture_output=True
        ).returncode == 0:
            return cmd
    return "unknown"


def query_rpm(sys_path: str) -> tuple[str, str, str] | None:
    """Query RPM for package name, version, and arch owning a file."""
    result = subprocess.run(
        ["rpm", "-qf", "--qf", "%{NAME}\t%{VERSION}-%{RELEASE}\t%{ARCH}", sys_path],
        capture_output=True, text=True,
    )
    if result.returncode != 0:
        return None
    parts = result.stdout.split("\t")
    if len(parts) != 3:
        return None
    return parts[0], parts[1], parts[2]


def rpm_file_modified(sys_path: str) -> bool:
    """Return True if rpm reports that the file's checksum differs from the package."""
    result = subprocess.run(
        ["rpm", "-Vf", sys_path], capture_output=True, text=True,
    )
    real_path = os.path.realpath(sys_path)
    for line in result.stdout.splitlines():
        # Lines look like "S.5....T.    /usr/lib64/libfoo.so.1.2.3"
        fields = line.split()
        if len(fields) >= 2 and fields[-1] == real_path and "5" in fields[0]:
            return True
    return False


def load_source_built(path: str | None = None) -> dict[str, dict]:
    """Map the real path of each source-built file to its component info."""
    if path is None:
        path = SOURCE_BUILT_MANIFEST
    try:
        with open(path) as f:
            data = json.load(f)
    except FileNotFoundError:
        return {}
    by_path: dict[str, dict] = {}
    for name, info in data.items():
        for file in info.get("files", []):
            by_path[os.path.realpath(file)] = {
                "name": name,
                "version": info["version"],
                "download_url": info.get("download_url"),
            }
    return by_path


def purl_for_generic(name: str, version: str, download_url: str | None) -> str:
    """Generate a package URL for a library built from upstream source."""
    purl = f"pkg:generic/{name}@{version}"
    if download_url:
        purl += f"?download_url={download_url}"
    return purl


def query_apk(sys_path: str) -> tuple[str, str] | None:
    """Query APK for package name and version owning a file."""
    result = subprocess.run(
        ["apk", "info", "--who-owns", sys_path],
        capture_output=True, text=True,
    )
    if result.returncode != 0 or "is owned by" not in result.stdout:
        return None
    # Output: "/usr/lib/libfoo.so.1 is owned by foo-1.2.3-r0"
    pkg_full = result.stdout.strip().split("is owned by ")[-1]
    # Split "foo-1.2.3-r0" into name and version.
    # APK names can contain hyphens; version starts at last hyphen before a digit.
    m = re.match(r"^(.+?)-(\d[^-]*(?:-r\d+)?)$", pkg_full)
    if m:
        return m.group(1), m.group(2)
    return pkg_full, "unknown"


def detect_base_image() -> str:
    """Detect the base image description."""
    for path in ("/etc/redhat-release", "/etc/alpine-release"):
        try:
            content = open(path).read().strip()
            if path == "/etc/alpine-release":
                return f"Alpine {content}"
            return content
        except FileNotFoundError:
            continue
    return "unknown"


def purl_for_rpm(name: str, version: str, arch: str) -> str:
    """Generate a package URL for an RPM package."""
    # Detect distro from /etc/os-release
    distro = "rocky"
    try:
        with open("/etc/os-release") as f:
            for line in f:
                if line.startswith("ID="):
                    distro = line.strip().split("=")[1].strip('"')
                    break
    except FileNotFoundError:
        pass
    return f"pkg:rpm/{distro}/{name}@{version}?arch={arch}"


def purl_for_apk(name: str, version: str) -> str:
    """Generate a package URL for an APK package."""
    arch = platform.machine()
    return f"pkg:apk/alpine/{name}@{version}?arch={arch}"


def main() -> None:
    if len(sys.argv) != 4:
        print(
            "Usage: generate_sbom.py <r-install-path> <r-version> <os-identifier>",
            file=sys.stderr,
        )
        sys.exit(1)

    r_path = Path(sys.argv[1]).resolve()
    r_version = sys.argv[2]
    os_id = sys.argv[3]

    manifest_path = r_path / "lib/R/lib/.libs/delocate-manifest.json"
    sbom_path = r_path / "lib/R/sbom.cdx.json"

    if not manifest_path.exists():
        print(f"ERROR: delocate manifest not found at {manifest_path}", file=sys.stderr)
        sys.exit(1)

    with open(manifest_path) as f:
        manifest = json.load(f)

    pkg_mgr = detect_pkg_manager()
    base_image = detect_base_image()
    source_built = load_source_built()

    # Group bundled files by source package (deduplicate)
    components: dict[str, dict] = {}
    for bundled_name, sys_path in manifest.items():
        if sys_path == "unknown" or not os.path.isfile(sys_path):
            continue
        src = source_built.get(os.path.realpath(sys_path))
        if src is not None:
            pkg_name = src["name"]
            if pkg_name not in components:
                components[pkg_name] = {
                    "version": src["version"],
                    "purl": purl_for_generic(
                        pkg_name, src["version"], src["download_url"]
                    ),
                    "files": [],
                }
            components[pkg_name]["files"].append(bundled_name)
        elif pkg_mgr == "rpm":
            info = query_rpm(sys_path)
            if info is None:
                continue
            pkg_name, pkg_version, pkg_arch = info
            if pkg_name not in components:
                components[pkg_name] = {
                    "version": pkg_version,
                    "purl": purl_for_rpm(pkg_name, pkg_version, pkg_arch),
                    "files": [],
                    "modified": [],
                }
            components[pkg_name]["files"].append(bundled_name)
            if rpm_file_modified(sys_path):
                print(
                    f"  WARNING: {sys_path} differs from RPM {pkg_name}-{pkg_version}; "
                    f"add it to {SOURCE_BUILT_MANIFEST} if it was built from source",
                    file=sys.stderr,
                )
                components[pkg_name]["modified"].append(bundled_name)
        elif pkg_mgr == "apk":
            info = query_apk(sys_path)
            if info is None:
                continue
            pkg_name, pkg_version = info
            if pkg_name not in components:
                components[pkg_name] = {
                    "version": pkg_version,
                    "purl": purl_for_apk(pkg_name, pkg_version),
                    "files": [],
                }
            components[pkg_name]["files"].append(bundled_name)

    # Build CycloneDX 1.5 SBOM
    sbom = {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "serialNumber": f"urn:uuid:{uuid.uuid4()}",
        "version": 1,
        "metadata": {
            "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "component": {
                "type": "application",
                "name": "Posit R",
                "version": r_version,
                "description": f"Portable R build ({os_id})",
            },
            "properties": [
                {"name": "posit:os-identifier", "value": os_id},
                {"name": "posit:base-image", "value": base_image},
            ],
        },
        "components": [],
    }

    for pkg_name, info in sorted(components.items()):
        properties = [
            {
                "name": "posit:bundled-files",
                "value": ", ".join(sorted(info["files"])),
            },
        ]
        if info.get("modified"):
            properties.append({
                "name": "posit:modified-from-package",
                "value": ", ".join(sorted(info["modified"])),
            })
        sbom["components"].append({
            "type": "library",
            "name": pkg_name,
            "version": info["version"],
            "purl": info["purl"],
            "properties": properties,
        })

    with open(sbom_path, "w") as f:
        json.dump(sbom, f, indent=2)
        f.write("\n")

    print(f"  Wrote {sbom_path} ({len(sbom['components'])} components)")


if __name__ == "__main__":
    main()
