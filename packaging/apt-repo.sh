#!/usr/bin/env bash
# Build OmniHook's signed apt repository (a "flat" one: everything in one
# folder) from a folder of .deb files.
#
#   packaging/apt-repo.sh <debs-dir> <out-dir> <gpg-key-id>
#
# Writes into <out-dir>:
#   omnihook_<version>_amd64.deb ...   the packages
#   Packages, Packages.gz              what's there, with sizes and SHA-256
#   Release                            checksums of the package lists
#   InRelease, Release.gpg             Release signed with the key
#   omnihook-archive-keyring.gpg       the public key (to check by hand)
#
# Users' apt reads it from (packaging/apt/omnihook.sources):
#   URIs: https://projectafterhours.github.io/OmniHook/apt/   Suites: ./
# and accepts it only if signed by the key in
# /usr/share/keyrings/omnihook-archive-keyring.gpg (shipped in the .deb).
#
# Needs only dpkg-deb, gzip, sha256sum, md5sum and gpg (with the private key
# imported). Used by .github/workflows/release.yml and for local tests.
set -euo pipefail

DEBS="${1:?folder of .deb files}"
OUT="${2:?output folder}"
KEY="${3:?gpg key id}"

mkdir -p "$OUT"
cp -f "$DEBS"/*.deb "$OUT"/
cd "$OUT"

: > Packages
for deb in $(ls -1 *.deb | sort -V); do
    dpkg-deb -f "$deb" >> Packages
    {
        echo "Filename: ./$deb"
        echo "Size: $(stat -c %s "$deb")"
        echo "MD5sum: $(md5sum "$deb" | cut -d' ' -f1)"
        echo "SHA256: $(sha256sum "$deb" | cut -d' ' -f1)"
        echo
    } >> Packages
done
gzip -9nkf Packages

{
    echo "Origin: ProjectAfterHours"
    echo "Label: OmniHook"
    echo "Description: OmniHook packages from ProjectAfterHours"
    echo "Architectures: amd64"
    echo "Date: $(LC_ALL=C date -u '+%a, %d %b %Y %H:%M:%S UTC')"
    echo "SHA256:"
    for f in Packages Packages.gz; do
        echo " $(sha256sum "$f" | cut -d' ' -f1) $(stat -c %s "$f") $f"
    done
} > Release

rm -f InRelease Release.gpg
gpg --batch --yes --local-user "$KEY" --clearsign -o InRelease Release
gpg --batch --yes --local-user "$KEY" --armor --detach-sign -o Release.gpg Release
gpg --batch --yes --export "$KEY" > omnihook-archive-keyring.gpg

echo "apt repository: $(grep -c '^Package:' Packages) package(s) in $OUT, signed by $KEY"
