#!/bin/bash
# Install or update ShodhKosha on a Mac:
#   curl -fsSL https://github.com/magnanijeevesh/ShodhKosha/releases/latest/download/install.sh | bash
# It copies the application to the Applications folder. Your library is not touched.
set -euo pipefail

main() {
    local url="https://github.com/magnanijeevesh/ShodhKosha/releases/latest/download/ShodhKosha-Mac-Apple-Silicon.dmg"
    local folder="${SHODHKOSHA_FOLDER:-/Applications}"  # both variables are for testing
    local package="${SHODHKOSHA_PACKAGE:-}"

    fail() { echo "ShodhKosha was not installed: $1" >&2; exit 1; }

    [ "$(uname -s)" = Darwin ] || fail "this installer is for Macs. On Windows use install.ps1."
    [ "$(sysctl -n hw.optional.arm64 2>/dev/null)" = 1 ] ||
        fail "the application needs an Apple silicon Mac (M1 or newer)."
    local major minor
    IFS=. read -r major minor _ <<< "$(sw_vers -productVersion).0"
    [ "$major" -gt 14 ] || { [ "$major" -eq 14 ] && [ "$minor" -ge 4 ]; } ||
        fail "the application needs macOS 14.4 or newer."
    [ -w "$folder" ] || { folder="$HOME/Applications"; mkdir -p "$folder"; }
    if pgrep -f "^$folder/ShodhKosha.app/" > /dev/null; then
        fail "it is open. Quit ShodhKosha, then run this again."
    fi

    work="$(mktemp -d)"
    trap 'hdiutil detach -quiet "$work/image" 2>/dev/null || true; rm -rf "$work"' EXIT
    if [ -z "$package" ]; then
        package="$work/ShodhKosha.dmg"
        echo "Downloading ShodhKosha (about 180 MB)..."
        curl -fL --progress-bar -o "$package" "$url" || fail "the download failed."
    fi
    mkdir "$work/image"
    hdiutil attach -quiet -nobrowse -readonly -mountpoint "$work/image" "$package" ||
        fail "the downloaded file could not be opened."

    # Copy completely and check before replacing an older version.
    local new="$folder/.ShodhKosha-new.app"
    rm -rf "$new"
    ditto "$work/image/ShodhKosha.app" "$new" || fail "it could not be copied to $folder."
    codesign --verify --deep --strict "$new" || { rm -rf "$new"; fail "the application is damaged."; }
    rm -rf "$folder/ShodhKosha.app"
    mv "$new" "$folder/ShodhKosha.app"
    echo "Installed in $folder. Open ShodhKosha from there like any other application."
    [ -n "${SHODHKOSHA_PACKAGE:-}" ] || open "$folder/ShodhKosha.app"
}

main
