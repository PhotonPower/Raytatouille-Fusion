# RPM for AlmaLinux / RHEL 10 (docs/build/almalinux10.md). Built from the source tree:
#   rpmbuild -bb packaging/linux/raytatouille-fusion.spec --define "_srcdir $PWD" \
#            --define "_topdir $PWD/build/rpmbuild" [--define "nurbforge_tag <tag>"]
%global nurbforge_tag_opt %{?nurbforge_tag:-DNFCAD_NURBFORGE_TAG=%{nurbforge_tag}}

Name:           raytatouille-fusion
Version:        1.8.0
Release:        1%{?dist}
Summary:        Desktop CAD front end for the Nurbforge NURBS kernel
License:        MIT AND MPL-2.0
URL:            https://github.com/PhotonPower/Raytatouille-Fusion

BuildRequires:  gcc-c++ cmake ninja-build git
BuildRequires:  qt6-qtbase-devel qt6-qtbase-private-devel qt6-qtsvg-devel qt6-qtshadertools-devel
Requires:       qt6-qtbase-gui qt6-qtsvg
Recommends:     python3
# the package was called nurbforge-cad before the renaming
Provides:       nurbforge-cad = %{version}-%{release}
Obsoletes:      nurbforge-cad < 0.0.2

%description
Desktop CAD with four views, object snaps, drawing and modelling commands on exact NURBS
geometry (Nurbforge kernel), STEP import and export.

%prep
cp %{_srcdir}/LICENSE %{_srcdir}/THIRD_PARTY_NOTICES.md .

%build
cmake -S %{_srcdir} -B build -G Ninja -DCMAKE_BUILD_TYPE=Release \
      -DCMAKE_INSTALL_PREFIX=%{_prefix} -DNFCAD_BUILD_TESTS=OFF %{nurbforge_tag_opt}
cmake --build build

%install
DESTDIR=%{buildroot} cmake --install build --component app

%files
%license LICENSE THIRD_PARTY_NOTICES.md
%{_bindir}/RaytatouilleFusion
%{_datadir}/applications/io.github.photonpower.RaytatouilleFusion.desktop
%{_datadir}/icons/hicolor/scalable/apps/io.github.photonpower.RaytatouilleFusion.svg
%{_datadir}/metainfo/io.github.photonpower.RaytatouilleFusion.metainfo.xml
# MIME types .rttf / .nfcad / .nfplugin (the shared-mime-info file trigger updates the database)
%{_datadir}/mime/packages/io.github.photonpower.RaytatouilleFusion.xml
%{_datadir}/raytatouille-fusion/

%changelog
* Fri Dec 04 2026 Raytatouille Fusion developers - 1.8.0-1
- Release 1.8.0: Gaussian beam, fibre source and thermoreflectance phase in the Raytracer, bounds in the node editor
* Wed Dec 02 2026 Raytatouille Fusion developers - 1.7.0-1
- Release 1.7.0: a further light source in the node workflow, manual chapter thermomechanics of the sample
* Tue Dec 01 2026 Raytatouille Fusion developers - 1.6.0-1
- Release 1.6.0: rigorous samples scanned, the thermoelastic block of hp-FEM, EHT with the reference scanned
* Tue Dec 01 2026 Raytatouille Fusion developers - 1.5.1-1
- Release 1.5.1: confocal workflows run again (socket names), the objective is stored in the document
* Tue Dec 01 2026 Raytatouille Fusion developers - 1.5.0-1
- Release 1.5.0: plugins for white-light interferometry (kli), confocal microscopy and ellipso-height topometry (eht)
* Mon Nov 30 2026 Raytatouille Fusion developers - 1.4.0-1
- Release 1.4.0: material as a property of objects and layers, app icon, Upgrade packages, camera follows its parameters, tool column flows back
* Sun Nov 29 2026 Raytatouille Fusion developers - 1.3.0-1
- Release 1.3.0: simulated materials for the Path Tracer (BSDF tables, rough surfaces, paints, coatings, patterns), Raytatouille luminaires as light sources
* Wed Nov 25 2026 Raytatouille Fusion developers - 1.2.1-1
- Release 1.2.1: Update drawing, Convert to model, Replace with for two-port gratings, near-plane fix
* Tue Nov 24 2026 Raytatouille Fusion developers - 1.2.0-1
- Release 1.2.0: hp-FEM plugin (gratings, field maps, workflow block, unit cell from CAD bodies)
* Sun Nov 22 2026 Raytatouille Fusion developers - 1.1.0-1
- Release 1.1.0: workflow (fields, spectra, polarisation), results as objects, block overviews
* Wed Nov 11 2026 Raytatouille Fusion developers - 1.0.0-1
- Release 1.0.0: plugins (Raytracer), universal macOS build, local crash reports
* Wed Nov 11 2026 Raytatouille Fusion developers - 0.0.1-1
- First package (milestone M7)
