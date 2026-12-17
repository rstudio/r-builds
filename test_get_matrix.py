"""Tests for get_matrix.py, focused on keeping the Cloudsmith platform mapping
in sync with the build matrix's source of truth (PLATFORMS in the Makefile)."""
import os
import subprocess

import get_matrix


def _makefile_platforms():
    """The authoritative platform list, straight from `make print-platforms`.

    Runs with a cleared MAKEFLAGS/MAKELEVEL and --no-print-directory so that
    invoking this while nested under `make unit-test` doesn't fold make's
    recursive "Entering directory" chatter into the platform list.
    """
    env = {**os.environ, 'MAKEFLAGS': '', 'MAKELEVEL': '0'}
    out = subprocess.check_output(
        ['make', '--no-print-directory', 'print-platforms'], text=True, env=env,
    )
    return set(out.split())


def test_every_platform_is_classified():
    """Every built platform must be mapped to a Cloudsmith distro or declared
    portable, so the cloudsmith-publish job never hits an unknown platform."""
    platforms = _makefile_platforms()
    classified = set(get_matrix.CLOUDSMITH_DISTROS) | get_matrix.PORTABLE_PLATFORMS
    missing = platforms - classified
    assert not missing, (
        f"Platforms not classified for Cloudsmith publishing: {sorted(missing)}. "
        f"Add each to CLOUDSMITH_DISTROS or PORTABLE_PLATFORMS in get_matrix.py."
    )


def test_no_stale_mappings():
    """Mappings must not reference platforms that were removed from PLATFORMS."""
    platforms = _makefile_platforms()
    classified = set(get_matrix.CLOUDSMITH_DISTROS) | get_matrix.PORTABLE_PLATFORMS
    stale = classified - platforms
    assert not stale, (
        f"Cloudsmith mappings for platforms no longer in PLATFORMS: {sorted(stale)}."
    )


def test_distro_and_portable_are_disjoint():
    overlap = set(get_matrix.CLOUDSMITH_DISTROS) & get_matrix.PORTABLE_PLATFORMS
    assert not overlap, f"Platforms both mapped and marked portable: {sorted(overlap)}"


def test_cloudsmith_info_deb_platform():
    assert get_matrix.cloudsmith_info('ubuntu-2604') == {
        'distro': 'ubuntu/resolute', 'pkg_type': 'deb', 'pkg_pattern': 'r-*.deb',
    }


def test_cloudsmith_info_rpm_platform():
    info = get_matrix.cloudsmith_info('fedora-43')
    assert info == {'distro': 'fedora/43', 'pkg_type': 'rpm', 'pkg_pattern': 'R-*.rpm'}


def test_cloudsmith_info_portable_is_none():
    assert get_matrix.cloudsmith_info('manylinux_2_28') is None
    assert get_matrix.cloudsmith_info('manylinux_2_34') is None


def test_cloudsmith_info_unknown_raises():
    try:
        get_matrix.cloudsmith_info('does-not-exist')
    except KeyError:
        return
    raise AssertionError("expected KeyError for unknown platform")


def _compose_services(path='builder/docker-compose.yml'):
    """Parse the compose file into {service_name: [lines]} using a simple
    indentation-based scan (stdlib only, per project convention)."""
    services = {}
    current = None
    with open(path) as f:
        for line in f:
            stripped = line.rstrip('\n')
            # Service names sit at 2-space indent, e.g. "  ubuntu-2604:"
            if stripped.startswith('  ') and not stripped.startswith('   ') \
                    and stripped.endswith(':'):
                current = stripped.strip()[:-1]
                services[current] = []
            elif current is not None:
                services[current].append(stripped)
    return services


def test_compose_distro_services_declare_package_version():
    """Every distro platform's Compose service passes PACKAGE_VERSION to the package script.

    Without it, the script defaults to version 1.
    Daily devel and next publishes then collide with the existing version 1 package in Cloudsmith.
    Portable platforms are exempt because they ship versionless tarballs and APK packages.
    """
    services = _compose_services()
    missing = []
    for platform in get_matrix.CLOUDSMITH_DISTROS:
        lines = services.get(platform)
        assert lines is not None, (
            f"No service named '{platform}' in builder/docker-compose.yml"
        )
        if not any('PACKAGE_VERSION=${PACKAGE_VERSION}' in l for l in lines):
            missing.append(platform)
    assert not missing, (
        f"Compose services missing PACKAGE_VERSION in environment: {missing}. "
        f"Add '- PACKAGE_VERSION=${{PACKAGE_VERSION}}' to each service's "
        f"environment in builder/docker-compose.yml."
    )


def test_distro_package_scripts_use_package_version():
    """Every Cloudsmith distro's package script sets PKG_VERSION from PACKAGE_VERSION.

    The script uses PKG_VERSION as the nFPM version so each daily build publishes a new version.
    """
    for platform in get_matrix.CLOUDSMITH_DISTROS:
        path = f'builder/package.{platform}'
        with open(path) as f:
            lines = f.read().splitlines()
        assert 'PKG_VERSION=${PACKAGE_VERSION:-1}' in lines, (
            f"{path} must set PKG_VERSION from PACKAGE_VERSION."
        )
        versions = [line for line in lines if line.startswith('version:')]
        assert versions == ['version: ${PKG_VERSION}'], (
            f"{path} must set the nFPM version to ${{PKG_VERSION}}."
        )
