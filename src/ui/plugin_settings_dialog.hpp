#pragma once

#include <QDialog>
#include <functional>

class QCheckBox;
class QLineEdit;
class QPlainTextEdit;
class QListWidget;
class QLabel;

namespace nfcad::plugins {
class PluginManager;
}

namespace nfcad::ui {

/// Plugins → Settings: Python interpreter (decision D5: your environment with the kernel
/// libraries) and plugin folders; shows the nfcad package location and loading problems.
class PluginSettingsDialog : public QDialog {
  Q_OBJECT
 public:
  PluginSettingsDialog(plugins::PluginManager* manager, QWidget* parent = nullptr);

 private:
  void apply();
  void checkEnvironment();
  void createEnvironment();
  /// Upgrades the plugins' packages in the interpreter above (pip install --upgrade, without
  /// editable installs); stops the plugins meanwhile when it is theirs, and starts them again.
  void upgradePackages();
  /// Asks before upgrading (tests replace it); true: go on.
  std::function<bool(const QString& text)> confirm;

  plugins::PluginManager* manager_;
  QLineEdit* python_ = nullptr;
  QListWidget* folders_ = nullptr;
  QCheckBox* developer_ = nullptr;
  QPlainTextEdit* report_ = nullptr;
  class QPushButton* upgrade_ = nullptr;
};

}  // namespace nfcad::ui
