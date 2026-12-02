cmake_minimum_required(VERSION 3.24)

project(RaytatouilleFusion
  VERSION 1.7.0
  DESCRIPTION "Desktop CAD front end for the Nurbforge NURBS kernel"
  HOMEPAGE_URL "https://github.com/PhotonPower/Raytatouille-Fusion"
  LANGUAGES C CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)
set(CMAKE_EXPORT_COMPILE_COMMANDS ON)

option(NFCAD_BUILD_TESTS        "Build unit tests"                  ON)
option(NFCAD_WARNINGS_AS_ERRORS "Treat compiler warnings as errors" OFF)

list(APPEND CMAKE_MODULE_PATH "${CMAKE_CURRENT_SOURCE_DIR}/cmake")
include(CadWarnings)

# ---------------------------------------------------------------- dependencies
# QRhi headers (rhi/qrhi.h) belong to the semi-public RHI API and require Qt6::GuiPrivate;
# ADR 0002 accepts this. The private-module warning is therefore silenced.
set(QT_NO_PRIVATE_MODULE_WARNING ON)
find_package(Qt6 6.8 REQUIRED COMPONENTS Core Gui Widgets Svg ShaderTools Concurrent Network)
if(Qt6_VERSION VERSION_GREATER_EQUAL 6.9)
  # Since Qt 6.9 private modules are separate packages; before, Qt6::GuiPrivate comes with Gui.
  find_package(Qt6 REQUIRED COMPONENTS GuiPrivate CorePrivate)
endif()
include(FindOrFetchNurbforge)   # -> Nurbforge::core (before AUTOMOC is switched on)
include(FetchCDT)               # -> CDT::headers
include(FetchMonocypher)        # -> nfcad_monocypher (plugin signatures)

qt_standard_project_setup(REQUIRES 6.8)

# ---------------------------------------------------------------- core library (no widgets)
# Layers below the widget layer; unit tested without a window (docs/architecture.md).
add_library(nfcad_core STATIC
  src/commands/drawing_commands.cpp
  src/commands/curve_commands.cpp
  src/commands/derived_curve_commands.cpp
  src/commands/curve_edit_commands.cpp
  src/commands/surface_create_commands.cpp
  src/commands/surface_blend_commands.cpp
  src/commands/surface_edit_commands.cpp
  src/commands/deform_commands.cpp
  src/commands/analysis_commands.cpp
  src/commands/view_drawing_commands.cpp
  src/commands/dimension_commands.cpp
  src/commands/command_util.cpp
  src/commands/mesh_commands.cpp
  src/commands/edit_commands.cpp
  src/commands/input_parser.cpp
  src/commands/solid_commands.cpp
  src/commands/surface_commands.cpp
  src/commands/transform_commands.cpp
  src/document/dimension.cpp
  src/document/document.cpp
  src/document/entity.cpp
  src/document/nfcad_io.cpp
  src/document/selection.cpp
  src/kernel/curve_features.cpp
  src/kernel/geometry_ops.cpp
  src/kernel/kernel_info.cpp
  src/kernel/properties.cpp
  src/kernel/step_import.cpp
  src/pick/picking.cpp
  src/plugins/distribution.cpp
  src/plugins/block_router.cpp
  src/plugins/plugin_host.cpp
  src/plugins/plugin_manager.cpp
  src/plugins/signature.cpp
  src/plugins/update_check.cpp
  ${CMAKE_CURRENT_BINARY_DIR}/generated/trusted_keys.cpp
  src/results/colormap.cpp
  src/results/result_store.cpp
  src/results/result_io.cpp
  src/results/result_export.cpp
  src/results/result_edit.cpp
  src/snap/snap_engine.cpp
  src/snap/snap_types.cpp
  src/support/crash_handler.cpp
  src/support/settings_migration.cpp
  src/tessellation/bvh.cpp
  src/tessellation/display_mesh.cpp
  src/tessellation/stl_export.cpp
  src/tessellation/tessellation_service.cpp
  src/tessellation/tessellator.cpp
  src/viewport/camera.cpp
  src/viewport/grid.cpp)
target_include_directories(nfcad_core PUBLIC ${CMAKE_CURRENT_SOURCE_DIR}/src)
# Nurbforge value types appear in document/ headers (ADR 0003), hence PUBLIC.
target_link_libraries(nfcad_core
  PUBLIC Qt6::Core Qt6::Gui Qt6::Concurrent Qt6::Network Nurbforge::core
  PRIVATE CDT::headers nfcad_monocypher)
# QZipReader / QZipWriter (plugin packages): QtCore private since Qt 6.9-ish, QtGui private before
target_link_libraries(nfcad_core PRIVATE Qt6::GuiPrivate)
if(TARGET Qt6::CorePrivate)
  target_link_libraries(nfcad_core PRIVATE Qt6::CorePrivate)
endif()
nfcad_set_warnings(nfcad_core)

# ---------------------------------------------------------------- GUI library
add_library(nfcad_gui STATIC
  src/app/command_controller.cpp
  src/app/demo_results.cpp
  src/app/plugin_actions.cpp
  src/app/file_actions.cpp
  src/app/main_window.cpp
  src/ui/tool_catalog.cpp
  src/ui/tool_box.cpp
  src/ui/layer_panel.cpp
  src/ui/model_tree_panel.cpp
  src/ui/image_view.cpp
  src/ui/node_editor.cpp
  src/ui/block_drawing.cpp
  src/ui/branch_panel.cpp
  src/ui/plugin_form.cpp
  src/ui/plugin_panel.cpp
  src/ui/plugin_settings_dialog.cpp
  src/ui/property_panel.cpp
  src/ui/results_panel.cpp
  src/ui/snap_bar.cpp
  src/render/line_renderer.cpp
  src/render/result_renderer.cpp
  src/render/scene.cpp
  src/render/scene_renderer.cpp
  src/viewport/dimension_overlay.cpp
  src/viewport/field_legend.cpp
  src/viewport/selection_rect.cpp
  src/viewport/snap_marker.cpp
  src/viewport/viewport.cpp
  src/viewport/viewport_grid.cpp)
target_link_libraries(nfcad_gui PUBLIC nfcad_core Qt6::Widgets Qt6::GuiPrivate Qt6::Svg)
nfcad_set_warnings(nfcad_gui)

qt_add_resources(nfcad_gui "nfcad_resources"
  PREFIX "/"
  BASE resources
  FILES resources/styles/dark.qss resources/app/raytatouille-fusion.svg)

# GLSL 440 -> .qsb for Metal, D3D, OpenGL, Vulkan (docs/rendering.md); served as :/shaders/*.qsb
qt_add_shaders(nfcad_gui "nfcad_shaders"
  PREFIX "/"
  BASE resources
  FILES
    resources/shaders/line.vert
    resources/shaders/line.frag
    resources/shaders/mesh.vert
    resources/shaders/mesh.frag
    resources/shaders/meshtex.vert
    resources/shaders/meshtex.frag)

# ---------------------------------------------------------------- application
# the app icon (master: resources/app/raytatouille-fusion.svg, rendered by tools/make_app_icons.sh)
set(_nfcad_app_icon "")
if(WIN32)
  set(_nfcad_app_icon resources/windows/app.rc)
elseif(APPLE)
  set(_nfcad_app_icon resources/macos/AppIcon.icns)
  set_source_files_properties(resources/macos/AppIcon.icns PROPERTIES MACOSX_PACKAGE_LOCATION Resources)
endif()
qt_add_executable(RaytatouilleFusion MACOSX_BUNDLE WIN32 src/app/main.cpp ${_nfcad_app_icon})
target_link_libraries(RaytatouilleFusion PRIVATE nfcad_gui)
nfcad_set_warnings(RaytatouilleFusion)
set_target_properties(RaytatouilleFusion PROPERTIES
  MACOSX_BUNDLE_GUI_IDENTIFIER "io.github.photonpower.raytatouillefusion"
  MACOSX_BUNDLE_BUNDLE_NAME "Raytatouille Fusion"
  MACOSX_BUNDLE_ICON_FILE AppIcon.icns
  MACOSX_BUNDLE_BUNDLE_VERSION "${PROJECT_VERSION}"
  MACOSX_BUNDLE_SHORT_VERSION_STRING "${PROJECT_VERSION}"
  # Qt's template plus the document types (.rttf, .nfcad, STEP, .nfplugin): Finder opens them here
  MACOSX_BUNDLE_INFO_PLIST "${CMAKE_CURRENT_SOURCE_DIR}/resources/macos/Info.plist.in")
# The commit of the build for Help → About (configure time; CMake configures again when HEAD moves)
set(NFCAD_COMMIT "unknown")
find_package(Git QUIET)
if(GIT_FOUND AND EXISTS "${CMAKE_CURRENT_SOURCE_DIR}/.git")
  execute_process(COMMAND "${GIT_EXECUTABLE}" describe --always --dirty --abbrev=10
                  WORKING_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}" OUTPUT_VARIABLE NFCAD_COMMIT
                  OUTPUT_STRIP_TRAILING_WHITESPACE ERROR_QUIET)
  execute_process(COMMAND "${GIT_EXECUTABLE}" rev-parse --symbolic-full-name HEAD
                  WORKING_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}" OUTPUT_VARIABLE _nfcad_git_ref
                  OUTPUT_STRIP_TRAILING_WHITESPACE ERROR_QUIET)
  foreach(_name HEAD ${_nfcad_git_ref})
    execute_process(COMMAND "${GIT_EXECUTABLE}" rev-parse --git-path "${_name}"
                    WORKING_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}" OUTPUT_VARIABLE _f
                    OUTPUT_STRIP_TRAILING_WHITESPACE ERROR_QUIET)
    if(_f AND NOT IS_ABSOLUTE "${_f}")
      set(_f "${CMAKE_CURRENT_SOURCE_DIR}/${_f}")
    endif()
    if(_f AND EXISTS "${_f}")
      set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${_f}")
    endif()
  endforeach()
  if(NOT NFCAD_COMMIT)
    set(NFCAD_COMMIT "unknown")
  endif()
endif()
target_compile_definitions(nfcad_core PUBLIC NFCAD_VERSION="${PROJECT_VERSION}" NFCAD_COMMIT="${NFCAD_COMMIT}"
                           PRIVATE NFCAD_PYTHON_SOURCE_DIR="${CMAKE_CURRENT_SOURCE_DIR}/python")

# Trusted plugin publisher keys (keys/trusted-publishers.txt, comments removed) are compiled in.
set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS keys/trusted-publishers.txt)
file(STRINGS keys/trusted-publishers.txt _nfcad_key_lines REGEX "^ed25519:")
list(JOIN _nfcad_key_lines "\n" NFCAD_TRUSTED_KEYS)
configure_file(src/plugins/trusted_keys.cpp.in generated/trusted_keys.cpp @ONLY)

# ---------------------------------------------------------------- tools
# Plugin keys and signatures: build/<preset>/tools/nfcad-plugin keygen | pubkey | sign | verify
add_executable(nfcad-plugin tools/nfcad_plugin.cpp)
target_link_libraries(nfcad-plugin PRIVATE nfcad_core)
nfcad_set_warnings(nfcad-plugin)
set_target_properties(nfcad-plugin PROPERTIES RUNTIME_OUTPUT_DIRECTORY ${CMAKE_BINARY_DIR}/tools)

# Demo / benchmark model: build/<preset>/tools/make_demo_model out.step [nx ny]
add_executable(make_demo_model tools/make_demo_model.cpp)
target_link_libraries(make_demo_model PRIVATE Nurbforge::core)
set_target_properties(make_demo_model PROPERTIES RUNTIME_OUTPUT_DIRECTORY ${CMAKE_BINARY_DIR}/tools)

# App icons from resources/app/raytatouille-fusion.svg: tools/make_app_icons.sh
add_executable(make_app_icons tools/make_app_icons.cpp)
target_link_libraries(make_app_icons PRIVATE Qt6::Gui Qt6::Svg)
set_target_properties(make_app_icons PROPERTIES RUNTIME_OUTPUT_DIRECTORY ${CMAKE_BINARY_DIR}/tools)

# ---------------------------------------------------------------- tests
if(NFCAD_BUILD_TESTS)
  enable_testing()
  add_subdirectory(tests)
endif()

# ---------------------------------------------------------------- install (packaging/README.md)
# Everything of the application is in the component "app":
#   cmake --install <build> --component app [--prefix <dir>]
# (the Nurbforge subproject's static library and headers are not part of it).
include(GNUInstallDirs)
install(TARGETS RaytatouilleFusion
  BUNDLE DESTINATION . COMPONENT app
  RUNTIME DESTINATION ${CMAKE_INSTALL_BINDIR} COMPONENT app)
# Python package for plugins (src/plugins/plugin_manager.cpp, nfcadPythonPath)
if(APPLE)
  set(_nfcad_py_dest RaytatouilleFusion.app/Contents/Resources/python)
elseif(WIN32)
  set(_nfcad_py_dest python)
else()
  set(_nfcad_py_dest ${CMAKE_INSTALL_DATADIR}/raytatouille-fusion/python)
endif()
install(DIRECTORY python/nfcad DESTINATION ${_nfcad_py_dest} COMPONENT app
        PATTERN "__pycache__" EXCLUDE)
# the plugins ship with the application (PluginManager::bundledFolder, loaded without signature)
install(DIRECTORY python/plugins DESTINATION ${_nfcad_py_dest} COMPONENT app
        PATTERN "__pycache__" EXCLUDE PATTERN "*.pyc" EXCLUDE PATTERN "*.agf" EXCLUDE
        PATTERN "SIGNATURE" EXCLUDE)
if(UNIX AND NOT APPLE)
  set(_nfcad_id io.github.photonpower.RaytatouilleFusion)
  install(FILES resources/linux/${_nfcad_id}.desktop
          DESTINATION ${CMAKE_INSTALL_DATADIR}/applications COMPONENT app)
  install(FILES resources/linux/${_nfcad_id}.svg
          DESTINATION ${CMAKE_INSTALL_DATADIR}/icons/hicolor/scalable/apps COMPONENT app)
  install(FILES resources/linux/${_nfcad_id}.metainfo.xml
          DESTINATION ${CMAKE_INSTALL_DATADIR}/metainfo COMPONENT app)
  # MIME types of the documents and plugin packages (shared-mime-info; the .desktop file names them)
  install(FILES resources/linux/${_nfcad_id}.mime.xml
          DESTINATION ${CMAKE_INSTALL_DATADIR}/mime/packages RENAME ${_nfcad_id}.xml COMPONENT app)
else()
  # Windows: windeployqt, macOS: macdeployqt into the installed application
  qt_generate_deploy_app_script(TARGET RaytatouilleFusion OUTPUT_SCRIPT _nfcad_deploy
                                NO_UNSUPPORTED_PLATFORM_ERROR)
  install(SCRIPT ${_nfcad_deploy} COMPONENT app)
  if(WIN32)
    install(FILES LICENSE DESTINATION . RENAME LICENSE.txt COMPONENT app)
    install(FILES THIRD_PARTY_NOTICES.md DESTINATION . COMPONENT app)
  endif()
endif()
