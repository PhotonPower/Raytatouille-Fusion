#pragma once

#include <QHash>
#include <QMainWindow>
#include <optional>
#include <QSet>

#include <QElapsedTimer>

class QAction;
class QActionGroup;
class QDockWidget;
class QLabel;
class QLineEdit;
class QPlainTextEdit;
class QProgressBar;
class QToolButton;
class QMenu;

class QTimer;

namespace nfcad::document {
class Document;
class Selection;
struct Entity;
}
namespace nfcad::render {
class Scene;
}
namespace nfcad::tessellation {
class TessellationService;
}
namespace nfcad::results {
class ResultStore;
}
namespace nfcad::plugins {
class PluginHost;
class PluginManager;
}
namespace nfcad::snap {
class SnapEngine;
struct SnapPoint;
}

namespace nfcad::ui {
class ImageView;
class NodeEditor;
class ModelTreePanel;
class PluginPanel;
class SnapBar;
class ToolBox;
}  // namespace nfcad::ui

namespace nfcad::viewport {
class Viewport;
class ViewportGrid;
}  // namespace nfcad::viewport

namespace nfcad::app {

/// Main window: tool column (left dock), 2x2 viewports (centre), view toolbar, command line,
/// status bar with snap toggles. Layout in docs/ui-concept.md.
class MainWindow : public QMainWindow {
  Q_OBJECT
 public:
  /// The window of a display block of the node workflow (created on first use; dockable).
  QDockWidget* openDisplay(const QString& id, const QString& type, const QString& title);
  explicit MainWindow(QWidget* parent = nullptr);
  ~MainWindow() override;

  /// Opens a .nfcad document or imports a STEP file (by extension). Returns false on errors
  /// (a message box has been shown unless `quiet`).
  bool openFile(const QString& path, bool quiet = false);
  /// A file to open from outside or from File → Open Recent (Finder double-click, QFileOpenEvent):
  /// a plugin package is installed, a document or STEP file replaces the document after asking
  /// to save the changes.
  void openRequested(const QString& path);
  /// The documents of File → Open Recent, newest first (QSettings "recentFiles").
  [[nodiscard]] static QStringList recentFiles();
  static constexpr int kMaxRecentFiles = 10;
  /// After a crash in the last session: points to the local crash report (once).
  void reportPreviousCrash();
  /// Benchmark: after loading and tessellation, orbits the perspective view for `frames`
  /// frames, prints timings to stdout and quits the application.
  void runBenchmarkWhenReady(int frames);
  /// Sets the display mode of all views by name ("wireframe", "surfaces", "shaded").
  void setDisplayModeAll(const QString& name);

 protected:
  void showEvent(QShowEvent* event) override;
  void closeEvent(QCloseEvent* event) override;
  /// QFileOpenEvent (macOS: a document opened in Finder or dropped on the Dock icon).
  bool eventFilter(QObject* watched, QEvent* event) override;

 private:
  // file handling (app/file_actions.cpp)
  void newDocument();
  void openDialog();
  void importStepDialog();
  void importStep(const QString& path, bool replace, bool quiet);
  bool save();
  bool saveAs();
  bool saveTo(const QString& path);
  void exportDialog(bool stl);
  /// Selected whole entities, or all displayed entities if nothing is selected.
  [[nodiscard]] std::vector<const document::Entity*> exportEntities() const;
  bool maybeSave();
  void updateTitle();
  /// Puts a document at the top of File → Open Recent.
  static void addRecentFile(const QString& path);
  static void removeRecentFile(const QString& path);
  void fillRecentMenu();
  void zoomExtentsWhenTessellated();
  void startBenchmark();

  // plugins (app/plugin_actions.cpp, docs/plugin-api.md)
  void createPlugins();
  void rebuildPluginUi();
  /// Plugins kept out of the side panels (settings "plugins/hidden").
  [[nodiscard]] QSet<QString> hiddenPlugins() const;
  void setHiddenPlugins(const QSet<QString>& ids);
  mutable std::optional<QSet<QString>> hidden_plugins_;
  void runPluginAction(plugins::PluginHost* host, const QString& action);
  void installPlugin(const QString& package = {});
  void checkForUpdates();
  void connectPlugin(plugins::PluginHost* host);

  void createMenus();
  void createViewToolBar();
  void createToolDock();
  void createCommandLine();
  void createStatusBar();
  void onActiveViewChanged(nfcad::viewport::Viewport* view);
  void onToolTriggered(const QString& tool_id);
  void showAbout();
  /// Runs the actions plugins mark as following the node workflow (e.g. the Raytracer's drawing);
  /// `forced`: also report plugins that are busy (the Update drawing button)
  void followWorkflow(bool forced);
  /// Runs the on_params_edit actions of the plugins in params_pending_ (e.g. the Path Tracer
  /// publishes its materials); a busy plugin is tried again a little later.
  void followParams();
  /// An opened document whose node workflow is an old socket graph (version 1): the Workflow
  /// plugin converts it into a model (Convert to model); the document is then modified and is
  /// saved as version 2. Without the plugin the editor says so and the graph stays as it is.
  void convertOldWorkflow();
  void createPanels();
  void deleteSelection();
  void hideSelection();
  void unhide();
  void selectAll();
  void updateHoverInfo();


  document::Document* doc_ = nullptr;
  document::Selection* selection_ = nullptr;
  results::ResultStore* results_ = nullptr;
  /// Line items of result drawings (rays) hidden with Hide; Unhide shows them again.
  std::vector<std::uint64_t> hidden_drawings_;
  plugins::PluginManager* plugins_ = nullptr;
  plugins::PluginHost* active_plugin_ = nullptr;
  bool plugin_started_on_empty_ = false;
  /// shortly after an edit of the node workflow, an opened document or a plugin that became ready:
  /// followWorkflow (the plugins describe their blocks' dialogs, the Raytracer draws)
  QTimer* follow_timer_ = nullptr;
  QTimer* params_timer_ = nullptr;  ///< runs the on_params_edit actions of params_pending_
  QSet<QString> params_pending_;
  QMenu* plugins_menu_ = nullptr;
  QProgressBar* job_progress_ = nullptr;
  QToolButton* job_cancel_ = nullptr;
  QPlainTextEdit* plugin_log_ = nullptr;
  ui::PluginPanel* plugin_panel_ = nullptr;
  QLabel* developer_banner_ = nullptr;
  ui::ImageView* image_view_ = nullptr;
  ui::NodeEditor* node_editor_ = nullptr;
  QHash<QString, QDockWidget*> display_docks_;
  std::uint64_t last_image_ = 0;
  snap::SnapEngine* snap_engine_ = nullptr;
  class CommandController* commands_ = nullptr;
  QLineEdit* command_line_ = nullptr;
  QToolButton* ortho_ = nullptr;
  ui::ModelTreePanel* model_tree_ = nullptr;
  tessellation::TessellationService* tessellator_ = nullptr;
  render::Scene* scene_ = nullptr;
  bool zoom_after_tessellation_ = false;
  QElapsedTimer load_timer_;
  int benchmark_frames_ = 0;

  QMenu* view_menu_ = nullptr;
  QMenu* recent_menu_ = nullptr;
  viewport::ViewportGrid* grid_ = nullptr;
  ui::ToolBox* toolbox_ = nullptr;
  ui::SnapBar* snapbar_ = nullptr;
  QDockWidget* tool_dock_ = nullptr;
  QActionGroup* display_modes_ = nullptr;
  QAction* hide_action_ = nullptr;    ///< Edit → Hide and the View toolbar (H)
  QAction* unhide_action_ = nullptr;  ///< Edit → Unhide and the View toolbar (Shift+H)
  QLabel* coords_ = nullptr;
  QLabel* active_view_ = nullptr;
  bool first_show_ = true;
};

}  // namespace nfcad::app
