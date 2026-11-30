#pragma once

#include <QWidget>
#include <cstdint>
#include <vector>

class QLabel;
class QPushButton;
class QTreeWidget;
class QTreeWidgetItem;

namespace nfcad::document {
class Document;
class Selection;
}  // namespace nfcad::document

namespace nfcad::ui {

/// Right dock: properties of the selection (docs/ui-concept.md). One item: name, layer, material
/// and the geometric data from kernel::describe; several items: layer, material and counts per
/// type. Layer and material are chosen in place (for every selected object at once); the
/// material is one the plugins offer, a name typed in, or "By layer".
class PropertyPanel : public QWidget {
  Q_OBJECT
 public:
  PropertyPanel(document::Document* doc, document::Selection* selection, QWidget* parent = nullptr);

 private:
  void refresh();
  void onItemChanged(QTreeWidgetItem* item, int column);
  void addAttribute();
  /// The selected whole objects (not parts of them): what Layer and Material change.
  [[nodiscard]] std::vector<std::uint64_t> wholeObjects() const;
  void addLayerRow(const std::vector<std::uint64_t>& ids);
  void addMaterialRow(const std::vector<std::uint64_t>& ids);

  document::Document* doc_;
  document::Selection* selection_;
  QLabel* header_ = nullptr;
  QTreeWidget* tree_ = nullptr;
  QPushButton* add_attribute_ = nullptr;
  bool refreshing_ = false;
};

}  // namespace nfcad::ui
