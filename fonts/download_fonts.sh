#!/bin/sh
# Download open-source fonts for Year Grid Calendar
# All fonts are licensed under the OFL (SIL Open Font License)

set -e

FONTS_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$FONTS_DIR"

echo "📥 Downloading open-source fonts for Year Grid Calendar"
echo "========================================================"
echo ""

# Create temporary directory
TMP_DIR=$(mktemp -d "${TMPDIR:-/tmp}/ygc-fonts.XXXXXX")
trap '[ -n "$TMP_DIR" ] && [ -d "$TMP_DIR" ] && rm -rf "$TMP_DIR"' EXIT

# Fonts are staged here and only copied into $FONTS_DIR after verification
STAGE_DIR="$TMP_DIR/staged"
mkdir -p "$STAGE_DIR"

# Verify staged fonts against the committed SHA256SUMS.
# Uses sha256sum (Linux/BusyBox, recent macOS) or shasum -a 256 (macOS).
verify_fonts() {
    if [ ! -f "$FONTS_DIR/SHA256SUMS" ]; then
        echo "❌ $FONTS_DIR/SHA256SUMS not found; refusing to install unverified fonts" >&2
        return 1
    fi
    if command -v sha256sum >/dev/null 2>&1; then
        (cd "$STAGE_DIR" && sha256sum -c "$FONTS_DIR/SHA256SUMS")
    elif command -v shasum >/dev/null 2>&1; then
        (cd "$STAGE_DIR" && shasum -a 256 -c "$FONTS_DIR/SHA256SUMS")
    else
        echo "❌ Neither sha256sum nor shasum is available" >&2
        return 1
    fi
}

# Function to download and extract font.
# Optional 4th argument: subdirectory of the archive to search, for archives
# that ship several builds of the same file name (keeps the choice deterministic).
download_font() {
    local name=$1
    local url=$2
    local files=$3
    local subdir=${4:-}

    echo "📦 Downloading $name..."
    curl -fsSL -o "$TMP_DIR/$name.zip" "$url"
    unzip -q "$TMP_DIR/$name.zip" -d "$TMP_DIR/$name"

    # Copy TTF files
    for file in $files; do
        find "$TMP_DIR/$name/$subdir" -name "$file" -exec cp {} "$STAGE_DIR/" \;
    done

    echo "✅ $name downloaded"
}

# Function to download single font files from pinned URLs into the stage.
# Arguments: display name, base URL (no trailing slash), file names.
# Like download_font, files are only staged here; they are verified and
# installed below.
download_file() {
    local name=$1
    local base_url=$2
    local files=$3

    echo "📦 Downloading $name..."
    for file in $files; do
        curl -fsSL -o "$STAGE_DIR/$file" "$base_url/$file"
    done
    echo "✅ $name downloaded"
}

# Pinned sources. Each print style needs a regular, bold and italic body face
# plus a title face; all are OFL, cover Cyrillic, and are static TrueType.
GOOGLE_FONTS=https://raw.githubusercontent.com/google/fonts/d09e8d5f6625799e52fd953a339dac3b3f18683b/ofl

# 1. PT Sans (ParaType) - style "clear"
echo ""
echo "1/8 PT Sans"
download_file "PT Sans" "$GOOGLE_FONTS/ptsans" \
    "PT_Sans-Web-Regular.ttf PT_Sans-Web-Bold.ttf PT_Sans-Web-Italic.ttf"

# 2. IBM Plex Sans Condensed - style "compact" (the google/fonts copy lacks
# Cyrillic, so use IBM's release)
echo ""
echo "2/8 IBM Plex Sans Condensed"
download_font "IBMPlexSansCondensed" \
    "https://github.com/IBM/plex/releases/download/%40ibm%2Fplex-sans-condensed%402.3.1/ibm-plex-sans-condensed.zip" \
    "IBMPlexSansCondensed-Regular.ttf IBMPlexSansCondensed-Bold.ttf IBMPlexSansCondensed-Italic.ttf" \
    "ibm-plex-sans-condensed/fonts/complete/ttf"

# 3. Oswald Bold - title face of style "compact"
echo ""
echo "3/8 Oswald"
download_file "Oswald" \
    "https://raw.githubusercontent.com/googlefonts/OswaldFont/89795261ac9eeb9aa8cd99f43982c4e4b0e53261/fonts/ttf" \
    "Oswald-Bold.ttf"

# 4. Source Serif 4 (Adobe) - style "classic"
echo ""
echo "4/8 Source Serif 4"
download_font "SourceSerif4" \
    "https://github.com/adobe-fonts/source-serif/releases/download/4.005R/source-serif-4.005_Desktop.zip" \
    "SourceSerif4-Regular.ttf SourceSerif4-Bold.ttf SourceSerif4-It.ttf" \
    "source-serif-4.005_Desktop/TTF"

# 5. Prata - title face of style "classic"
echo ""
echo "5/8 Prata"
download_file "Prata" "$GOOGLE_FONTS/prata" "Prata-Regular.ttf"

# 6. IBM Plex Sans - style "modern"
echo ""
echo "6/8 IBM Plex Sans"
download_font "IBMPlexSans" \
    "https://github.com/IBM/plex/releases/download/%40ibm%2Fplex-sans%401.3.6/ibm-plex-sans.zip" \
    "IBMPlexSans-Regular.ttf IBMPlexSans-Bold.ttf IBMPlexSans-Italic.ttf" \
    "ibm-plex-sans/fonts/complete/ttf"

# 7. Unbounded Black - title face of style "modern"
echo ""
echo "7/8 Unbounded"
download_file "Unbounded" \
    "https://raw.githubusercontent.com/googlefonts/unbounded/f3ec43228a864a72487e41552e2140efab9884ea/fonts/ttf" \
    "Unbounded-Black.ttf"

# 8. Noto Sans (Google) - style "neutral"
echo ""
echo "8/8 Noto Sans"
download_font "NotoSans" \
    "https://github.com/notofonts/latin-greek-cyrillic/releases/download/NotoSans-v2.013/NotoSans-v2.013.zip" \
    "NotoSans-Regular.ttf NotoSans-Bold.ttf NotoSans-Italic.ttf" \
    "NotoSans/googlefonts/ttf"

echo ""
echo "🔒 Verifying SHA-256 checksums..."
if ! verify_fonts; then
    echo "❌ Font checksum verification FAILED; nothing installed" >&2
    exit 1
fi
# Install exactly the verified files listed in SHA256SUMS
awk '{print $2}' "$FONTS_DIR/SHA256SUMS" | while read -r font; do
    cp "$STAGE_DIR/$font" "$FONTS_DIR/"
done

echo ""
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
echo "✅ All fonts downloaded and verified!"
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
echo ""
echo "📁 Fonts installed in: $FONTS_DIR"
echo ""
echo "Fonts available:"
ls -1 *.ttf 2>/dev/null | sed 's/^/  - /'
echo ""
echo "All fonts cover Latin and Cyrillic and are licensed under the OFL"
echo "Free for personal and commercial use"
echo ""
