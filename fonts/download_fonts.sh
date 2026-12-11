#!/bin/sh
# Download open-source fonts for Year Grid Calendar
# All fonts are licensed under OFL (Open Font License) or Apache 2.0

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

# 1. Noto Sans (Google) - Excellent Unicode support, includes Cyrillic
# License: OFL
echo ""
echo "1/5 Noto Sans - Universal coverage with Cyrillic support"
download_font "NotoSans" \
    "https://github.com/notofonts/latin-greek-cyrillic/releases/download/NotoSans-v2.013/NotoSans-v2.013.zip" \
    "NotoSans-Regular.ttf NotoSans-Bold.ttf NotoSans-Italic.ttf" \
    "NotoSans/googlefonts/ttf"

# 2. Inter (Rasmus Andersson) - Designed for screens, excellent legibility
# License: OFL
echo ""
echo "2/5 Inter - Optimized for digital displays"
download_font "Inter" \
    "https://github.com/rsms/inter/releases/download/v4.0/Inter-4.0.zip" \
    "Inter-Regular.ttf Inter-Bold.ttf"

# 3. Roboto (Google) - Clean and modern
# License: Apache 2.0
echo ""
echo "3/5 Roboto - Modern geometric sans-serif"
download_font "Roboto" \
    "https://github.com/googlefonts/roboto/releases/download/v2.138/roboto-unhinted.zip" \
    "Roboto-Regular.ttf Roboto-Bold.ttf Roboto-Italic.ttf"

# 4. Montserrat (Julieta Ulanovsky) - Beautiful geometric sans
# License: OFL
echo ""
echo "4/5 Montserrat - Elegant geometric design"
download_font "Montserrat" \
    "https://github.com/JulietaUla/Montserrat/archive/refs/tags/v9.000.zip" \
    "Montserrat-Regular.ttf Montserrat-Bold.ttf Montserrat-Italic.ttf"

# 5. Source Sans Pro (Adobe) - Professional and versatile
# License: OFL
echo ""
echo "5/5 Source Sans Pro - Adobe's professional sans-serif"
download_font "SourceSansPro" \
    "https://github.com/adobe-fonts/source-sans/releases/download/3.052R/TTF-source-sans-3.052R.zip" \
    "SourceSans3-Regular.ttf SourceSans3-Bold.ttf SourceSans3-It.ttf"

# Rename Source Sans files to simpler names
if [ -f "$STAGE_DIR/SourceSans3-Regular.ttf" ]; then
    mv "$STAGE_DIR/SourceSans3-Regular.ttf" "$STAGE_DIR/SourceSansPro-Regular.ttf"
    mv "$STAGE_DIR/SourceSans3-Bold.ttf" "$STAGE_DIR/SourceSansPro-Bold.ttf"
    mv "$STAGE_DIR/SourceSans3-It.ttf" "$STAGE_DIR/SourceSansPro-Italic.ttf"
fi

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
echo "These fonts support:"
echo "  ✓ Latin characters"
echo "  ✓ Cyrillic characters (Noto Sans, Roboto)"
echo "  ✓ Numbers and punctuation"
echo "  ✓ Common symbols"
echo ""
echo "All fonts are licensed under OFL or Apache 2.0"
echo "Free for personal and commercial use"
echo ""
