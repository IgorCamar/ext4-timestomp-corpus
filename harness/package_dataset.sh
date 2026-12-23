#!/usr/bin/env bash
# Pack the corpus for publication: images with their manifests, and the raw tool
# output. Every image is verified first and SHA256SUMS lists every file.
#
# Run inside the VM, after harness/evaluate.py:
#     bash harness/package_dataset.sh 0.1.0
set -euo pipefail
export LC_ALL=C PYTHONDONTWRITEBYTECODE=1
version=${1:?usage: package_dataset.sh VERSION}
cd "$(dirname "$0")/.."
repo=$PWD
out=$repo/build/ext4-timestomp-corpus-$version
[ ! -e "$out" ] || { echo "$out already exists; remove it first" >&2; exit 1; }

shopt -s nullglob
manifests=(build/*.manifest.json)
[ "${#manifests[@]}" -eq "$(ls recipes/*.yaml | wc -l)" ] || { echo "build/ is not complete" >&2; exit 1; }

# Work on a copy inside the VM: tar rejects files read from the shared folder,
# because their metadata changes while they are read.
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
mkdir "$work/images" "$work/raw" "$work/out"
cp --sparse=always build/*.img build/*.manifest.json "$work/images/"
cp results/raw/* "$work/raw/"

for m in "$work"/images/*.manifest.json; do
    s=$(basename "$m" .manifest.json)
    python3 harness/verify_manifest.py "$m" >/dev/null || { echo "$s does not verify" >&2; exit 1; }
    compgen -G "$work/raw/$s.*" >/dev/null || { echo "$s has no raw output" >&2; exit 1; }
done

# the datasheet links to other pages of docs/, which are not in the package
sed -E "s#\]\(([a-z]+\.md)\)#](https://github.com/IgorCamar/ext4-timestomp-corpus/blob/v$version/docs/\1)#g" \
    docs/datasheet.md > "$work/out/README.md"
cp LICENSE-DATA "$work/out/LICENSE"
cd "$work"
sha256sum images/* raw/* > out/SHA256SUMS
for part in images raw; do
    tar --owner=0 --group=0 --numeric-owner --mode=u=rwX,go=rX -czf "out/$part.tar.gz" "$part"
done
cp -r out "$out"
ls -lh "$out"
