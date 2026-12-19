#!/usr/bin/env bash
# OmniHook: prepare a release locally. Bumps VERSION, commits and tags.
# It pushes nothing: it prints the push command for you to check and run.
# Pushing the tag makes GitHub Actions build the .deb in public
# (.github/workflows/release.yml), with a checksum and build attestation.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
CURRENT=$(cat "$ROOT/VERSION")
echo "Current version: $CURRENT"
read -r -p "New version (X.Y.Z): " VERSION
if [[ ! "$VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
    echo "Version must look like 1.3.0"; exit 1
fi
if [ -n "$(git -C "$ROOT" status --porcelain)" ]; then
    echo "Commit or stash your changes first."; exit 1
fi
echo "$VERSION" > "$ROOT/VERSION"
git -C "$ROOT" add VERSION
git -C "$ROOT" commit -m "OmniHook $VERSION"
git -C "$ROOT" tag -a "v$VERSION" -m "OmniHook $VERSION"
echo
echo "Tagged v$VERSION locally. Check it, then publish with:"
echo "  git push origin HEAD v$VERSION"
echo "(make sure 'origin' is your OmniHook repository: git remote -v)"
