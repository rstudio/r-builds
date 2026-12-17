#!/usr/bin/env bash
set -ex

SCRIPT_DIR="$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")"
# retry repeats commands that access flaky distro mirrors.
RETRY="${SCRIPT_DIR}/../builder/retry.sh"

# Move on from an unreachable mirror after 3 seconds instead of the default 60.
# zypper waits out the timeout for every file, so one dead mirror can add hours.
sed -i 's/^# *download.connect_timeout = .*/download.connect_timeout = 3/' /etc/zypp/zypp.conf
grep -q '^download.connect_timeout = 3$' /etc/zypp/zypp.conf

# Install quick install script prerequisites
if ! command -v curl > /dev/null 2>&1; then
    "$RETRY" sh -c 'zypper --non-interactive refresh --force && zypper --non-interactive install curl'
fi

# Run the quick install script. Use a locally built file if present, otherwise from the CDN.
tmpdir=$(mktemp -d)
cp -r "${SCRIPT_DIR}/../builder/integration/tmp/${OS_IDENTIFIER}/." "$tmpdir" > /dev/null 2>&1 || true
(cd "$tmpdir" && SCRIPT_ACTION=install R_VERSION="${R_VERSION}" RUN_UNATTENDED=1 "$RETRY" "${SCRIPT_DIR}/../install.sh")

# Show RPM info
rpm -qi "R-${R_VERSION}"

"${SCRIPT_DIR}/test-r.sh"

zypper --non-interactive remove "R-${R_VERSION}"

if [ -d "/opt/R/${R_VERSION}" ]; then
    echo "Failed to uninstall completely"
    exit 1
fi
