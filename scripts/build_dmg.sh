#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APP_NAME="WhatsAppClient"
DIST_APP="${ROOT_DIR}/dist/${APP_NAME}.app"
DMG_NAME="${APP_NAME}.dmg"
DMG_PATH="${ROOT_DIR}/dist/${DMG_NAME}"
DMG_STAGE="${ROOT_DIR}/build/dmg"

if ! command -v hdiutil >/dev/null 2>&1; then
  echo "hdiutil not found. This script must be run on macOS."
  exit 1
fi

if [[ ! -d "${DIST_APP}" ]]; then
  echo "Missing ${DIST_APP}. Building app bundle first."
  "${ROOT_DIR}/scripts/build_mac.sh"
fi

rm -rf "${DMG_STAGE}"
mkdir -p "${DMG_STAGE}"
cp -R "${DIST_APP}" "${DMG_STAGE}/"

if [[ ! -e "${DMG_STAGE}/Applications" ]]; then
  ln -s /Applications "${DMG_STAGE}/Applications"
fi

hdiutil create \
  -volname "${APP_NAME}" \
  -srcfolder "${DMG_STAGE}" \
  -ov -format UDZO \
  "${DMG_PATH}"

echo "DMG created at ${DMG_PATH}"
