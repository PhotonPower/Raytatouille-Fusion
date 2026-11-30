#include "ui/property_panel.hpp"

#include <QComboBox>
#include <QHeaderView>
#include <QInputDialog>
#include <QLineEdit>
#include <QPushButton>
#include <QLabel>
#include <QPointer>
#include <QTimer>
#include <QTreeWidget>
#include <QVBoxLayout>
#include <algorithm>
#include <map>
#include <optional>

#include "document/document.hpp"
#include "document/selection.hpp"
#include "kernel/properties.hpp"

namespace nfcad::ui {

PropertyPanel::PropertyPanel(document::Document* doc, document::Selection* selection,
                             QWidget* parent)
    : QWidget(parent), doc_(doc), selection_(selection) {
  auto* layout = new QVBoxLayout(this);
  layout->setContentsMargins(4, 4, 4, 4);
  header_ = new QLabel(this);
  header_->setObjectName(QStringLiteral("propertyHeader"));
  header_->setWordWrap(true);
  layout->addWidget(header_);
  tree_ = new QTreeWidget(this);
  tree_->setColumnCount(2);
  tree_->setHeaderLabels({tr("Property"), tr("Value")});
  tree_->setRootIsDecorated(false);
  tree_->setAlternatingRowColors(true);
  tree_->header()->setSectionResizeMode(0, QHeaderView::ResizeToContents);
  tree_->setTextElideMode(Qt::ElideMiddle);
  layout->addWidget(tree_);
  add_attribute_ = new QPushButton(tr("Add attribute…"), this);
  add_attribute_->setToolTip(tr("Free key / value data saved with the document, e.g. "
                                "rtt.role = mirror or sim.inactive = true"));
  layout->addWidget(add_attribute_);
  connect(add_attribute_, &QPushButton::clicked, this, &PropertyPanel::addAttribute);
  connect(tree_, &QTreeWidget::itemChanged, this, &PropertyPanel::onItemChanged);

  connect(selection_, &document::Selection::changed, this, &PropertyPanel::refresh);
  connect(doc_, &document::Document::entityChanged, this, &PropertyPanel::refresh);
  connect(doc_, &document::Document::layersChanged, this, &PropertyPanel::refresh);
  connect(doc_, &document::Document::materialsChanged, this, &PropertyPanel::refresh);
  refresh();
}

namespace {
constexpr int kAttributeKeyRole = Qt::UserRole + 1;

/// Typed value from text: true / false, numbers, else text.
QVariant parse_value(const QString& text) {
  const QString t = text.trimmed();
  if (t.compare(QLatin1String("true"), Qt::CaseInsensitive) == 0) return true;
  if (t.compare(QLatin1String("false"), Qt::CaseInsensitive) == 0) return false;
  bool ok = false;
  const double d = t.toDouble(&ok);
  if (ok) return d;
  return t;
}

/// Attributes shown as their own rows, not in the list of attributes.
bool own_row(const QString& key) {
  return key == document::kMaterialAttribute || key == QLatin1String("pt.material");
}

const document::Entity* single_entity(const document::Document* doc, const document::Selection* s) {
  if (s->items().size() != 1) return nullptr;
  const document::SelectionItem& i = *s->items().begin();
  return i.sub.kind == document::SubElement::Kind::None ? doc->entity(i.entity) : nullptr;
}
}  // namespace

std::vector<std::uint64_t> PropertyPanel::wholeObjects() const {
  std::vector<std::uint64_t> ids;
  for (const document::SelectionItem& i : selection_->items()) {
    if (i.sub.kind == document::SubElement::Kind::None && doc_->entity(i.entity) != nullptr) ids.push_back(i.entity);
  }
  return ids;
}

void PropertyPanel::addLayerRow(const std::vector<std::uint64_t>& ids) {
  auto* row = new QTreeWidgetItem(tree_, {tr("Layer")});
  auto* box = new QComboBox;
  box->setObjectName(QStringLiteral("layerChoice"));
  box->setToolTip(tr("Moves the selected objects to this layer"));
  std::optional<document::LayerId> common;
  bool mixed = false;
  for (std::uint64_t id : ids) {
    const document::LayerId l = doc_->entity(id)->layer;
    mixed = mixed || (common && *common != l);
    common = l;
  }
  for (const document::Layer& l : doc_->layers()) {
    box->addItem(l.name, static_cast<uint>(l.id));
    if (!mixed && common && *common == l.id) box->setCurrentIndex(box->count() - 1);
  }
  if (mixed) {
    box->setPlaceholderText(tr("(several)"));
    box->setCurrentIndex(-1);
  }
  connect(box, &QComboBox::activated, this, [this, box, ids](int index) {
    const auto layer = static_cast<document::LayerId>(box->itemData(index).toUInt());
    // after Qt has finished with the combo box: the change rebuilds this panel
    QTimer::singleShot(0, this, [this, ids, layer] {
      doc_->assignLayer(std::vector<document::EntityId>(ids.begin(), ids.end()), layer);
    });
  });
  tree_->setItemWidget(row, 1, box);
}

void PropertyPanel::addMaterialRow(const std::vector<std::uint64_t>& ids) {
  auto* row = new QTreeWidgetItem(tree_, {tr("Material")});
  auto* box = new QComboBox;
  box->setObjectName(QStringLiteral("materialChoice"));
  box->setEditable(true);
  box->setInsertPolicy(QComboBox::NoInsert);
  box->setToolTip(tr("The material of the selected objects for the Path Tracer: one of the list, a name "
                     "typed in, or By layer (the layer's material, see Layers)"));
  // one own material (or none) for all objects, and one layer material for all of them
  std::optional<QString> own;
  std::optional<QString> by_layer;
  bool mixed = false;
  bool layers_mixed = false;
  for (std::uint64_t id : ids) {
    const document::Entity* e = doc_->entity(id);
    bool has_own = false;
    const QString m = doc_->materialOf(*e, &has_own);
    const QString o = has_own ? m : QString();
    mixed = mixed || (own && *own != o);
    own = o;
    const document::Layer* l = doc_->layer(e->layer);
    const QString lm = l != nullptr ? l->material : QString();
    layers_mixed = layers_mixed || (by_layer && *by_layer != lm);
    by_layer = lm;
  }
  const QString layer_text = layers_mixed || !by_layer ? tr("By layer")
                             : by_layer->isEmpty()     ? tr("By layer (none)")
                                                       : tr("By layer (%1)").arg(*by_layer);
  box->addItem(layer_text, QString());
  box->setItemData(0, tr("No material of their own: the objects take their layer's"), Qt::ToolTipRole);
  bool listed = !own || own->isEmpty();
  for (const document::MaterialEntry& m : doc_->materials()) {
    box->addItem(m.name, m.name);
    box->setItemData(box->count() - 1, m.kind.isEmpty() ? m.plugin : QStringLiteral("%1 · %2").arg(m.kind, m.plugin),
                     Qt::ToolTipRole);
    listed = listed || (own && *own == m.name);
  }
  if (!listed) {  // a name no plugin offers (yet): kept, and marked
    box->addItem(*own, *own);
    box->setItemData(box->count() - 1, tr("No running plugin offers this material"), Qt::ToolTipRole);
  }
  if (mixed) {
    box->setCurrentIndex(-1);
    box->lineEdit()->setPlaceholderText(tr("(several)"));
  } else {
    box->setCurrentIndex(own && !own->isEmpty() ? box->findData(*own) : 0);
  }
  const auto apply = [this, ids](const QString& material) {
    QTimer::singleShot(0, this, [this, ids, material] {
      doc_->setMaterial(std::vector<document::EntityId>(ids.begin(), ids.end()), material);
    });
  };
  connect(box, &QComboBox::activated, this, [box, apply](int index) { apply(box->itemData(index).toString()); });
  // a name typed in (Enter or leaving the field); the text of a listed entry means that entry
  connect(box->lineEdit(), &QLineEdit::editingFinished, this, [box = QPointer<QComboBox>(box), apply] {
    if (box == nullptr) return;
    const QString text = box->currentText().trimmed();
    if (text.isEmpty()) return;
    const int index = box->findText(text);
    apply(index >= 0 ? box->itemData(index).toString() : text);  // no change: no undo step
  });
  tree_->setItemWidget(row, 1, box);
}

void PropertyPanel::addAttribute() {
  const document::Entity* e = single_entity(doc_, selection_);
  if (e == nullptr) return;
  bool ok = false;
  const QString text = QInputDialog::getText(this, tr("Add attribute"), tr("key = value"),
                                             QLineEdit::Normal, QStringLiteral("sim.inactive = true"), &ok);
  if (!ok) return;
  const qsizetype eq = text.indexOf(QLatin1Char('='));
  const QString key = (eq < 0 ? text : text.left(eq)).trimmed();
  if (key.isEmpty()) return;
  doc_->setAttribute(e->id, key, eq < 0 ? QVariant(true) : parse_value(text.mid(eq + 1)));
}

void PropertyPanel::onItemChanged(QTreeWidgetItem* item, int column) {
  if (refreshing_ || column != 1) return;
  const QString key = item->data(0, kAttributeKeyRole).toString();
  const document::Entity* e = single_entity(doc_, selection_);
  if (key.isEmpty() || e == nullptr) return;
  // an empty value removes the attribute
  doc_->setAttribute(e->id, key, item->text(1).trimmed().isEmpty() ? QVariant() : parse_value(item->text(1)));
}

void PropertyPanel::refresh() {
  refreshing_ = true;
  struct Done {
    bool& flag;
    ~Done() { flag = false; }
  } done{refreshing_};
  tree_->clear();
  add_attribute_->setEnabled(single_entity(doc_, selection_) != nullptr);
  const auto& items = selection_->items();
  if (items.empty()) {
    header_->setText(tr("Nothing selected"));
    return;
  }
  auto add = [this](const QString& k, const QString& v) {
    auto* row = new QTreeWidgetItem(tree_, {k, v});
    row->setToolTip(1, v);
  };
  if (items.size() == 1) {
    const document::SelectionItem& item = *items.begin();
    const document::Entity* e = doc_->entity(item.entity);
    if (e == nullptr) return;
    QString title = e->name.isEmpty() ? tr("Entity %1").arg(e->id) : e->name;
    if (item.sub.kind != document::SubElement::Kind::None) {
      title += QStringLiteral(" · ") + document::sub_element_name(item.sub);
    }
    header_->setText(QStringLiteral("<b>%1</b>").arg(title.toHtmlEscaped()));
    if (item.sub.kind == document::SubElement::Kind::None) {
      addLayerRow({e->id});
      addMaterialRow({e->id});
    } else {
      const document::Layer* layer = doc_->layer(e->layer);
      add(tr("Layer"), layer != nullptr ? layer->name : QString());
      add(tr("Material"), doc_->materialOf(*e));
    }
    add(tr("Id"), QString::number(e->id));
    for (const auto& [k, v] : kernel::describe(*e->geometry, item.sub)) add(k, v);
    const bool listed = std::any_of(e->attributes.keyBegin(), e->attributes.keyEnd(),
                                    [](const QString& k) { return !own_row(k); });
    if (item.sub.kind == document::SubElement::Kind::None && listed) {
      auto* section = new QTreeWidgetItem(tree_, {tr("Attributes")});
      QFont bold = section->font(0);
      bold.setBold(true);
      section->setFont(0, bold);
      for (auto it = e->attributes.cbegin(); it != e->attributes.cend(); ++it) {
        if (own_row(it.key())) continue;
        auto* row = new QTreeWidgetItem(tree_, {it.key(), it.value().toString()});
        row->setData(0, kAttributeKeyRole, it.key());
        row->setFlags(row->flags() | Qt::ItemIsEditable);
        row->setToolTip(1, tr("Double-click to edit; empty removes the attribute"));
      }
    }
    return;
  }
  header_->setText(tr("<b>%n items selected</b>", nullptr, static_cast<int>(items.size())));
  if (const std::vector<std::uint64_t> whole = wholeObjects(); !whole.empty()) {
    addLayerRow(whole);
    addMaterialRow(whole);
  }
  std::map<QString, int> counts;
  for (const document::SelectionItem& i : items) {
    const document::Entity* e = doc_->entity(i.entity);
    if (e == nullptr) continue;
    const QString kind = i.sub.kind == document::SubElement::Kind::None
                             ? document::kind_name(document::kind_of(*e->geometry))
                             : document::sub_element_name({i.sub.kind, -1}).section(QLatin1Char(' '), 0, 0);
    ++counts[kind];
  }
  for (const auto& [kind, n] : counts) add(kind, QString::number(n));
}

}  // namespace nfcad::ui
