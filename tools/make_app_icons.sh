#!/bin/sh
# Renders resources/app/raytatouille-fusion.svg into the committed platform icons:
#   resources/windows/app.ico, resources/macos/AppIcon.icns, resources/linux/<id>.svg
# Run after a change of the SVG, from the repository root, with a configured build:
#   tools/make_app_icons.sh [build/debug]
set -e
build=${1:-build/debug}
cmake --build "$build" --target make_app_icons
tmp=$(mktemp -d)
"$build/tools/make_app_icons" resources/app/raytatouille-fusion.svg "$tmp"
cp "$tmp/app.ico" resources/windows/app.ico
if command -v iconutil >/dev/null; then
  iconutil -c icns "$tmp/AppIcon.iconset" -o resources/macos/AppIcon.icns
else
  echo "iconutil (macOS) not found: resources/macos/AppIcon.icns not renewed" >&2
fi
cp resources/app/raytatouille-fusion.svg resources/linux/io.github.photonpower.RaytatouilleFusion.svg
echo "PNG previews: $tmp/png"
