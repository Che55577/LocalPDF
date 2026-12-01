#!/usr/bin/env bash
# Run the release bundles headlessly so a loader failure blocks publication.
set -euo pipefail

assets="${1:?usage: scripts/smoke-linux-bundles.sh <bundle-directory>}"
shopt -s nullglob
appimages=("$assets"/*.AppImage)
debs=("$assets"/*.deb)
if (( ${#appimages[@]} != 1 || ${#debs[@]} != 1 )); then
  echo "Expected exactly one AppImage and one .deb in $assets" >&2
  exit 1
fi

scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
# Copy the AppImage because the package directory may be mounted read-only.
install -m 755 "${appimages[0]}" "$scratch/LocalPDF.AppImage"
dpkg-deb --extract "${debs[0]}" "$scratch/deb"
cat > "$scratch/input.ps" <<'PS'
%!PS-Adobe-3.0
/Helvetica findfont 18 scalefont setfont
50 700 moveto (LOCALPDF-FIRST) show showpage
50 700 moveto (LOCALPDF-SECOND) show showpage
PS
gs -dSAFER -dBATCH -dNOPAUSE -q -sDEVICE=pdfwrite \
  -sOutputFile="$scratch/input.pdf" "$scratch/input.ps"

expected_version=$(dpkg-deb -f "${debs[0]}" Version)
echo "Testing Linux release $expected_version on $(getconf GNU_LIBC_VERSION)"
check_bundle() {
  local program="$1"
  local output="$2"
  local version pages content
  version=$(timeout 60s "$program" --version)
  [[ "$version" == "LocalPDF $expected_version" ]]
  timeout 60s "$program" extract "$scratch/input.pdf" --pages 2 -o "$output"
  pages=$(LC_ALL=C pdfinfo "$output" | awk '$1 == "Pages:" {print $2}')
  content=$(pdftotext -nopgbrk "$output" -)
  [[ "$pages" == 1 && "$content" == "LOCALPDF-SECOND" ]]
}

check_bundle "$scratch/deb/usr/bin/localpdf" "$scratch/deb-output.pdf"
# GitHub Actions runners and the Debian container can use the AppImage runtime without FUSE.
export APPIMAGE_EXTRACT_AND_RUN=1
check_bundle "$scratch/LocalPDF.AppImage" "$scratch/appimage-output.pdf"
