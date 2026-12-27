#!/bin/bash
set -Eeuo pipefail

RELEASE_VERSION="1.0.1"
RELEASE_URL="https://github.com/theeaffliatecoach-wq/The-Table-Plugin-for-OpenLP/releases/download/v1.0.1/The-Table-Plugin-for-OpenLP-1.0.1.zip"
EXPECTED_SHA256="4583F64E576987C584510DA1E449AA99705A33DFE61DC1B74C779ED12B1386A4"

STAGE="$(mktemp -d "${TMPDIR:-/tmp}/thetable-bootstrap.XXXXXX")"
cleanup() {
    rm -rf "$STAGE"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
trap 'exit 129' HUP

fail() {
    printf 'ERROR: %s\n' "$1" >&2
    exit 1
}

printf '\nThe Table for OpenLP - macOS Bootstrap\n'
printf 'Release: %s\n' "$RELEASE_VERSION"

command -v curl >/dev/null 2>&1 || fail "curl is required."
command -v unzip >/dev/null 2>&1 || fail "unzip is required."
command -v shasum >/dev/null 2>&1 || fail "shasum is required."

ZIP_PATH="$STAGE/The-Table-Plugin.zip"

printf 'Downloading official release...\n'
curl --fail --location --silent --show-error \
    --retry 3 --retry-delay 2 --connect-timeout 20 \
    "$RELEASE_URL" \
    --output "$ZIP_PATH"

printf 'Verifying release checksum...\n'
ACTUAL_SHA256="$(shasum -a 256 "$ZIP_PATH" | awk '{print tolower($1)}')"
EXPECTED_SHA256="$(printf '%s' "$EXPECTED_SHA256" | tr '[:upper:]' '[:lower:]')"

if [[ "$ACTUAL_SHA256" != "$EXPECTED_SHA256" ]]; then
    fail "Release ZIP checksum verification failed. The installer will not run."
fi

printf 'Checksum verified.\n'

printf 'Extracting release...\n'
unzip -q "$ZIP_PATH" -d "$STAGE"

PACKAGE_ROOT="$STAGE/The-Table"
INSTALLER="$PACKAGE_ROOT/install-macos.sh"

[[ -f "$INSTALLER" ]] || fail "macOS installation engine is missing."
[[ -f "$PACKAGE_ROOT/VERSION" ]] || fail "VERSION file is missing."
[[ -f "$PACKAGE_ROOT/checksums/SHA256SUMS" ]] || fail "Checksum manifest is missing."
[[ -f "$PACKAGE_ROOT/plugin/thetable/thetableplugin.py" ]] || fail "Plugin payload is missing."
[[ -f "$PACKAGE_ROOT/database/thetable.sqlite" ]] || fail "Database payload is missing."

PACKAGE_VERSION="$(tr -d '\r\n' < "$PACKAGE_ROOT/VERSION")"

[[ "$PACKAGE_VERSION" == "$RELEASE_VERSION" ]] ||
    fail "Unexpected package version: $PACKAGE_VERSION"

printf 'Package structure verified.\n'
printf 'Starting the macOS installation engine...\n\n'

bash "$INSTALLER" "$@"
