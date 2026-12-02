#!/usr/bin/env bash
# Пакети для Linux з уже зібраного dist/diskid (див. build_linux.sh):
#   dist/diskid_<версія>_amd64.deb     — Debian, Ubuntu, Mint
#   dist/diskid-<версія>-1.x86_64.rpm  — Fedora, RHEL, Rocky/Alma, openSUSE
# Потрібні: dpkg-deb (є в Debian/Ubuntu) і/або rpmbuild
#   (Debian/Ubuntu: sudo apt install rpm; Fedora: sudo dnf install rpm-build).
# Скрипт збирає ті пакети, для яких знайдено інструмент. Права root не потрібні.
#
# Встановлення:  sudo apt install ./dist/diskid_*_amd64.deb
#                sudo dnf install ./dist/diskid-*.x86_64.rpm
# Після встановлення: команда «diskid» і пункт меню «Ідентифікатор носіїв».
set -euo pipefail
cd "$(dirname "$0")/.."

BIN=dist/diskid
[ -x "$BIN" ] || { echo "Немає $BIN — спершу запустіть build/build_linux.sh"; exit 1; }

VERSION=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' diskid/__init__.py)
MAINTAINER=${DISKID_MAINTAINER:-"DiskID maintainers <diskid@localhost>"}
SUMMARY="Brand, model and serial number of connected storage devices"
DESCRIPTION="DiskID shows the brand, model and serial number of connected USB flash
drives and hard disks for registering storage media. Graphical interface,
no administrator rights needed, device contents are never read."

# --- спільне дерево файлів пакета ---------------------------------------------
STAGE=build/.pkg/root
rm -rf build/.pkg
install -Dm755 "$BIN" "$STAGE/usr/bin/diskid"
install -Dm644 assets/icon.png "$STAGE/usr/share/icons/hicolor/256x256/apps/diskid.png"
install -Dm644 README.md "$STAGE/usr/share/doc/diskid/README.md"
mkdir -p "$STAGE/usr/share/applications"
cat > "$STAGE/usr/share/applications/diskid.desktop" <<DESKTOP
[Desktop Entry]
Type=Application
Name=Ідентифікатор носіїв
Name[en]=DiskID
GenericName=Серійні номери носіїв
Comment=Марка, модель і серійний номер підключених носіїв
Comment[en]=Brand, model and serial number of connected drives
Exec=/usr/bin/diskid
Icon=diskid
Terminal=false
Categories=Utility;
Keywords=USB;flash;disk;serial;флешка;диск;серійний;
DESKTOP

built=0

# --- .deb -------------------------------------------------------------------
if command -v dpkg-deb >/dev/null; then
    DEB=build/.pkg/deb
    cp -a "$STAGE" "$DEB"
    mkdir -p "$DEB/DEBIAN"
    SIZE_KB=$(du -sk "$DEB/usr" | cut -f1)
    {
        echo "Package: diskid"
        echo "Version: $VERSION"
        echo "Architecture: amd64"
        echo "Maintainer: $MAINTAINER"
        echo "Installed-Size: $SIZE_KB"
        echo "Depends: libc6 (>= 2.35)"
        echo "Section: utils"
        echo "Priority: optional"
        echo "Homepage: https://github.com/ZubD/DiskID"
        echo "Description: $SUMMARY"
        echo "$DESCRIPTION" | sed 's/^/ /'
    } > "$DEB/DEBIAN/control"
    cat > "$DEB/DEBIAN/postinst" <<'SH'
#!/bin/sh
set -e
command -v update-desktop-database >/dev/null && update-desktop-database -q /usr/share/applications || true
command -v gtk-update-icon-cache >/dev/null && gtk-update-icon-cache -q -t /usr/share/icons/hicolor || true
exit 0
SH
    cp "$DEB/DEBIAN/postinst" "$DEB/DEBIAN/postrm"
    chmod 755 "$DEB/DEBIAN/postinst" "$DEB/DEBIAN/postrm"
    dpkg-deb --root-owner-group --build "$DEB" "dist/diskid_${VERSION}_amd64.deb" >/dev/null
    echo "Готово: dist/diskid_${VERSION}_amd64.deb"
    built=1
else
    echo "dpkg-deb не знайдено — .deb пропущено"
fi

# --- .rpm -------------------------------------------------------------------
if command -v rpmbuild >/dev/null; then
    TOP="$(pwd)/build/.pkg/rpm"
    mkdir -p "$TOP"/{BUILD,RPMS,SOURCES,SPECS,SRPMS,BUILDROOT}
    cat > "$TOP/SPECS/diskid.spec" <<SPEC
Name:           diskid
Version:        $VERSION
Release:        1
Summary:        $SUMMARY
License:        Proprietary
URL:            https://github.com/ZubD/DiskID
Packager:       $MAINTAINER
ExclusiveArch:  x86_64
# Готовий файл PyInstaller: не можна обрізати (strip) — архів усередині зіпсується.
%global debug_package %{nil}
%global __os_install_post %{nil}
%global __strip /bin/true
%global _build_id_links none
AutoReqProv:    no
Requires:       glibc >= 2.35

%description
$DESCRIPTION

%install
mkdir -p %{buildroot}
cp -a $(pwd)/$STAGE/. %{buildroot}/

%post
command -v update-desktop-database >/dev/null && update-desktop-database -q %{_datadir}/applications || :
command -v gtk-update-icon-cache >/dev/null && gtk-update-icon-cache -q -t %{_datadir}/icons/hicolor || :

%postun
command -v update-desktop-database >/dev/null && update-desktop-database -q %{_datadir}/applications || :

%files
%attr(0755,root,root) /usr/bin/diskid
/usr/share/applications/diskid.desktop
/usr/share/icons/hicolor/256x256/apps/diskid.png
%doc /usr/share/doc/diskid/README.md
SPEC
    rpmbuild --quiet --define "_topdir $TOP" --target x86_64 -bb "$TOP/SPECS/diskid.spec"
    cp "$TOP"/RPMS/x86_64/diskid-"$VERSION"-1.x86_64.rpm dist/
    echo "Готово: dist/diskid-${VERSION}-1.x86_64.rpm"
    built=1
else
    echo "rpmbuild не знайдено — .rpm пропущено (Debian/Ubuntu: sudo apt install rpm)"
fi

[ "$built" = 1 ] || { echo "Не знайдено ні dpkg-deb, ні rpmbuild"; exit 1; }
