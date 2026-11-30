// Layers (current layer, lock, delete, material), the undo steps of layers and group names, the
// modified state of visibility changes, and materials of objects and layers (Properties).
#include <QApplication>
#include <QComboBox>
#include <QLineEdit>
#include <QFile>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QPushButton>
#include <QSignalSpy>
#include <QTemporaryDir>
#include <QTest>
#include <QTreeWidget>
#include <functional>
#include <nurbforge/nurbforge.hpp>

#include "document/document.hpp"
#include "document/nfcad_io.hpp"
#include "document/selection.hpp"
#include "render/scene.hpp"
#include "tessellation/tessellation_service.hpp"
#include "ui/layer_panel.hpp"
#include "ui/property_panel.hpp"

using nfcad::document::Document;
using nfcad::document::Entity;
using nfcad::document::EntityId;
using nfcad::document::GroupId;
using nfcad::document::Layer;
using nfcad::document::LayerContents;
using nfcad::document::LayerId;
using nfcad::document::make_entity;
using nfcad::document::MaterialEntry;
using nfcad::document::Selection;

namespace {
std::vector<EntityId> two(Document& doc) {
  return doc.addEntities({make_entity(nf::Vec3{0, 0, 0}, QStringLiteral("a")),
                          make_entity(nf::Vec3{1, 0, 0}, QStringLiteral("b"))},
                         QStringLiteral("add"));
}

Layer layer(const QString& name, QColor color = QColor(Qt::red)) { return {0, name, std::move(color), true}; }
}  // namespace

class TestLayers : public QObject {
  Q_OBJECT
 private slots:
  void newRenameRecolourAreUndoSteps() {
    Document doc;
    const LayerId l = doc.addLayer(layer(QStringLiteral("L1")));
    QVERIFY(l != 0);
    QVERIFY(doc.isModified());
    QCOMPARE(doc.undoStack()->count(), 1);
    doc.renameLayer(l, QStringLiteral("Optics"));
    doc.setLayerColor(l, QColor(Qt::blue));
    QCOMPARE(doc.undoStack()->count(), 3);
    QCOMPARE(doc.layer(l)->name, QStringLiteral("Optics"));
    QCOMPARE(doc.layer(l)->color, QColor(Qt::blue));

    doc.undoStack()->undo();
    QCOMPARE(doc.layer(l)->color, QColor(Qt::red));
    doc.undoStack()->undo();
    QCOMPARE(doc.layer(l)->name, QStringLiteral("L1"));
    doc.undoStack()->undo();
    QVERIFY(doc.layer(l) == nullptr);
    QVERIFY(!doc.isModified());  // back where it started
    doc.undoStack()->redo();
    QCOMPARE(doc.layer(l)->name, QStringLiteral("L1"));  // the same id again
    // nothing changed: no undo step
    const int n = doc.undoStack()->count();
    doc.renameLayer(l, QStringLiteral("L1"));
    doc.renameLayer(l, QString());  // empty names are not taken
    QCOMPARE(doc.undoStack()->count(), n);
  }

  void groupRenameIsAnUndoStep() {
    Document doc;
    const auto ids = two(doc);
    const GroupId g = doc.groupEntities(ids, QStringLiteral("parts"));
    doc.markSaved();
    doc.renameGroup(g, QStringLiteral("optics"));
    QCOMPARE(doc.group(g)->name, QStringLiteral("optics"));
    QVERIFY(doc.isModified());
    doc.undoStack()->undo();
    QCOMPARE(doc.group(g)->name, QStringLiteral("parts"));
    QVERIFY(!doc.isModified());
  }

  void visibilityMarksTheDocumentModified() {
    // visibility, lock and the current layer are saved with the document: no undo steps, but
    // closing asks to save
    Document doc;
    const auto ids = two(doc);
    const GroupId g = doc.groupEntities({ids[0]}, QStringLiteral("g"));
    const LayerId l = doc.addLayer(layer(QStringLiteral("L1")));
    doc.markSaved();
    const int steps = doc.undoStack()->count();
    auto check = [&](const char* what, const std::function<void()>& change) {
      doc.markSaved();
      QSignalSpy modified(&doc, &Document::modificationChanged);
      change();
      QVERIFY2(doc.isModified(), what);
      QVERIFY2(modified.count() >= 1, what);
      QCOMPARE(doc.undoStack()->count(), steps);
    };
    check("layer hidden", [&] { doc.setLayerVisible(l, false); });
    check("layer locked", [&] { doc.setLayerLocked(l, true); });
    check("current layer", [&] { doc.setCurrentLayer(l); });
    check("object hidden", [&] { doc.setEntityVisible(ids[1], false); });
    check("unhide", [&] { QCOMPARE(doc.showHiddenEntities(), std::size_t{1}); });
    check("group hidden", [&] { doc.setGroupVisible(g, false); });
    check("isolate", [&] { doc.isolate({ids[1]}); });
    check("show all", [&] { doc.showAll(); });
    // no change: not modified
    doc.markSaved();
    doc.showAll();
    doc.setLayerVisible(l, true);
    doc.setEntityVisible(ids[0], true);
    QVERIFY(!doc.isModified());
  }

  void newObjectsGoToTheCurrentLayer() {
    Document doc;
    QCOMPARE(doc.currentLayer(), LayerId{0});
    const LayerId l = doc.addLayer(layer(QStringLiteral("L1")));
    doc.setCurrentLayer(l);
    // drawn (commands: addEntities / apply)
    const auto ids = two(doc);
    QCOMPARE(doc.entity(ids[0])->layer, l);
    nfcad::document::Edit edit;
    edit.add.push_back(make_entity(nf::Vec3{2, 0, 0}));
    Entity kept = make_entity(nf::Vec3{3, 0, 0});
    kept.layer = 0;  // a result that keeps the layer of its source (Boolean)
    edit.add.push_back(kept);
    const auto added = doc.apply(std::move(edit), QStringLiteral("edit"));
    QCOMPARE(doc.entity(added[0])->layer, l);
    QCOMPARE(doc.entity(added[1])->layer, LayerId{0});
    // made by a plugin (live insert)
    const EntityId live = doc.insert(make_entity(nf::Vec3{4, 0, 0}));
    QCOMPARE(doc.entity(live)->layer, l);
    // undo / redo puts objects back on the layer they were made on
    doc.setCurrentLayer(0);
    doc.undoStack()->undo();
    doc.undoStack()->undo();
    doc.undoStack()->redo();
    QCOMPARE(doc.entity(ids[1])->layer, l);
    // a deleted current layer falls back to Default
    QVERIFY(doc.removeLayer(l, LayerContents::MoveToDefault));
    QCOMPARE(doc.entity(ids[1])->layer, LayerId{0});
    QCOMPARE(doc.currentLayer(), LayerId{0});
  }

  void deleteLayer() {
    Document doc;
    const LayerId keep = doc.addLayer(layer(QStringLiteral("keep")));
    const LayerId l = doc.addLayer(layer(QStringLiteral("doomed"), QColor(Qt::green)));
    const LayerId after = doc.addLayer(layer(QStringLiteral("after")));
    doc.setCurrentLayer(l);
    const auto ids = two(doc);
    QCOMPARE(doc.entityCount(l), std::size_t{2});
    QVERIFY(!doc.removeLayer(0, LayerContents::MoveToDefault));  // Default stays
    QVERIFY(!doc.removeLayer(99, LayerContents::MoveToDefault));

    // objects to Default: one undo step for both
    const int steps = doc.undoStack()->count();
    QVERIFY(doc.removeLayer(l, LayerContents::MoveToDefault));
    QCOMPARE(doc.undoStack()->count(), steps + 1);
    QVERIFY(doc.layer(l) == nullptr);
    QCOMPARE(doc.entity(ids[0])->layer, LayerId{0});
    QCOMPARE(doc.displayColor(*doc.entity(ids[0])), doc.layer(0)->color);
    doc.undoStack()->undo();
    QCOMPARE(doc.layers()[2].id, l);  // in its place again
    QCOMPARE(doc.layers()[3].id, after);
    QCOMPARE(doc.entity(ids[0])->layer, l);
    QCOMPARE(doc.displayColor(*doc.entity(ids[0])), QColor(Qt::green));
    QCOMPARE(doc.currentLayer(), l);

    // objects deleted
    QVERIFY(doc.removeLayer(l, LayerContents::Delete));
    QVERIFY(doc.entity(ids[0]) == nullptr && doc.entity(ids[1]) == nullptr);
    QVERIFY(doc.layer(keep) != nullptr);
    doc.undoStack()->undo();
    QVERIFY(doc.entity(ids[0]) != nullptr);
    QCOMPARE(doc.entity(ids[1])->layer, l);
    doc.undoStack()->redo();
    QVERIFY(doc.entity(ids[0]) == nullptr);
  }

  void lockedObjectsCannotBeSelected() {
    Document doc;
    Selection selection;
    selection.attach(&doc);
    nfcad::tessellation::TessellationService service;
    nfcad::render::Scene scene(&doc, &service);
    const LayerId l = doc.addLayer(layer(QStringLiteral("frame")));
    doc.setCurrentLayer(l);
    const auto ids = two(doc);
    selection.apply({{ids[0], {}}, {ids[1], {}}}, Selection::Mode::Replace);
    QCOMPARE(selection.entities().size(), std::size_t{2});

    doc.setLayerLocked(l, true);  // what was selected leaves the selection
    QVERIFY(selection.empty());
    QVERIFY(doc.isLocked(ids[0]));
    QVERIFY(doc.isDisplayed(*doc.entity(ids[0])));  // still shown
    QVERIFY(scene.items().at(ids[0]).locked);
    selection.apply({{ids[0], {}}}, Selection::Mode::Replace);
    QVERIFY(selection.empty());
    selection.apply({{ids[0], {}}}, Selection::Mode::Toggle);
    QVERIFY(selection.empty());

    doc.setLayerLocked(l, false);
    QVERIFY(!scene.items().at(ids[0]).locked);
    selection.apply({{ids[0], {}}}, Selection::Mode::Replace);
    QCOMPARE(selection.entities().size(), std::size_t{1});
    // moved to a locked layer: out of the selection
    const LayerId locked = doc.addLayer(layer(QStringLiteral("locked")));
    doc.setLayerLocked(locked, true);
    doc.assignLayer({ids[0]}, locked);
    QVERIFY(selection.empty());
  }

  void savedWithTheDocument() {
    QTemporaryDir dir;
    const QString path = dir.filePath(QStringLiteral("layers.rttf"));
    Document doc;
    const LayerId l = doc.addLayer(layer(QStringLiteral("locked")));
    const LayerId c = doc.addLayer(layer(QStringLiteral("current")));
    doc.setLayerLocked(l, true);
    doc.setCurrentLayer(c);
    two(doc);
    QVERIFY(nfcad::document::save_nfcad(doc, path).isEmpty());

    Document back;
    QJsonObject extra;
    QCOMPARE(nfcad::document::load_nfcad(back, path, &extra), QString());
    QVERIFY(back.layer(l)->locked);
    QVERIFY(!back.layer(c)->locked);
    QCOMPARE(back.currentLayer(), c);
    QVERIFY(!back.isModified());
    QVERIFY(!extra.contains(QStringLiteral("current_layer")));  // the document's own section

    // files without the keys (before) and with an unknown current layer still load
    const QString old = dir.filePath(QStringLiteral("old.rttf"));
    QFile f(old);
    QVERIFY(f.open(QIODevice::WriteOnly));
    const QJsonObject file{
        {"format", "nfcad"}, {"version", 2}, {"units", "mm"}, {"current_layer", 7},
        {"layers", QJsonArray{QJsonObject{{"id", 0}, {"name", "Default"}, {"color", "#bec6d2"}, {"visible", true}},
                              QJsonObject{{"id", 1}, {"name", "L"}, {"color", "#ff0000"}, {"visible", true}}}},
        {"entities", QJsonArray{QJsonObject{{"id", "3"}, {"name", "p"}, {"layer", 1}, {"visible", true},
                                            {"geometry", QJsonObject{{"type", "point"}, {"point", QJsonArray{1, 2, 3}}}}}}}};
    f.write(QJsonDocument(file).toJson());
    f.close();
    Document before;
    QCOMPARE(nfcad::document::load_nfcad(before, old), QString());
    QCOMPARE(before.currentLayer(), LayerId{0});
    QVERIFY(!before.layer(1)->locked);
    QCOMPARE(before.entity(3)->layer, LayerId{1});

    // an unlocked layer and the Default current layer write nothing new (older readers)
    Document plain;
    two(plain);
    QVERIFY(nfcad::document::save_nfcad(plain, path).isEmpty());
    QFile written(path);
    QVERIFY(written.open(QIODevice::ReadOnly));
    const QJsonObject root = QJsonDocument::fromJson(written.readAll()).object();
    QVERIFY(!root.contains(QStringLiteral("current_layer")));
    QVERIFY(!root["layers"].toArray()[0].toObject().contains(QStringLiteral("locked")));
  }

  void materialsOfObjectsAndLayers() {
    Document doc;
    const LayerId l = doc.addLayer(layer(QStringLiteral("paint")));
    auto ids = two(doc);
    doc.assignLayer(ids, l);
    QCOMPARE(doc.materialOf(*doc.entity(ids[0])), QString());

    // the layer's material: an undo step, taken by objects without their own
    QSignalSpy layers(&doc, &Document::layersChanged);
    doc.setLayerMaterial(l, QStringLiteral("white"));
    QCOMPARE(layers.count(), 1);
    bool own = true;
    QCOMPARE(doc.materialOf(*doc.entity(ids[0]), &own), QStringLiteral("white"));
    QVERIFY(!own);
    doc.renameLayer(l, QStringLiteral("Paint"));  // keeps the material
    QCOMPARE(doc.layer(l)->material, QStringLiteral("white"));
    doc.undoStack()->undo();
    doc.undoStack()->undo();
    QCOMPARE(doc.layer(l)->material, QString());
    doc.undoStack()->redo();
    QCOMPARE(doc.layer(l)->material, QStringLiteral("white"));

    // an object's own material wins; one undo step for all; empty: by layer again
    const int steps = doc.undoStack()->index();
    doc.setMaterial(ids, QStringLiteral("aluminium"));
    QCOMPARE(doc.undoStack()->index(), steps + 1);
    QCOMPARE(doc.entity(ids[1])->attributes.value(QStringLiteral("material")).toString(), QStringLiteral("aluminium"));
    QCOMPARE(doc.materialOf(*doc.entity(ids[1]), &own), QStringLiteral("aluminium"));
    QVERIFY(own);
    doc.setMaterial(ids, QStringLiteral("aluminium"));  // no change: no step
    QCOMPARE(doc.undoStack()->index(), steps + 1);
    doc.setMaterial({ids[0]}, {});
    QCOMPARE(doc.materialOf(*doc.entity(ids[0])), QStringLiteral("white"));
    doc.undoStack()->undo();
    QCOMPARE(doc.materialOf(*doc.entity(ids[0])), QStringLiteral("aluminium"));

    // the Path Tracer's attribute of documents before 1.4 is read, and replaced when set
    doc.setAttribute(ids[0], QStringLiteral("material"), {});
    doc.setAttribute(ids[0], QStringLiteral("pt.material"), QStringLiteral("glass"));
    QCOMPARE(doc.materialOf(*doc.entity(ids[0])), QStringLiteral("glass"));
    doc.setMaterial({ids[0]}, QStringLiteral("mirror"));
    QVERIFY(!doc.entity(ids[0])->attributes.contains(QStringLiteral("pt.material")));

    // what plugins offer: merged and sorted, a signal only on a change, gone with the plugin
    QSignalSpy offered(&doc, &Document::materialsChanged);
    doc.setPluginMaterials(QStringLiteral("pathtracer"), {{QStringLiteral("white"), QStringLiteral("diffuse"), {}},
                                                          {QStringLiteral("glass"), QStringLiteral("glass"), {}}});
    doc.setPluginMaterials(QStringLiteral("other"), {{QStringLiteral("brass"), {}, {}},
                                                     {QStringLiteral("white"), QStringLiteral("x"), {}}});
    doc.setPluginMaterials(QStringLiteral("other"), {{QStringLiteral("brass"), {}, {}},
                                                     {QStringLiteral("white"), QStringLiteral("x"), {}}});
    QCOMPARE(offered.count(), 2);
    std::vector<MaterialEntry> all = doc.materials();
    QCOMPARE(static_cast<int>(all.size()), 3);
    QCOMPARE(all[0].name, QStringLiteral("brass"));
    QCOMPARE(all[2].name, QStringLiteral("white"));
    QCOMPARE(all[2].plugin, QStringLiteral("other"));  // the first plugin by id offers it
    doc.setPluginMaterials(QStringLiteral("other"), {});
    QCOMPARE(static_cast<int>(doc.materials().size()), 2);
    QCOMPARE(offered.count(), 3);
  }

  void layerMaterialSaved() {
    QTemporaryDir dir;
    const QString path = dir.filePath(QStringLiteral("materials.rttf"));
    Document doc;
    const LayerId l = doc.addLayer(layer(QStringLiteral("paint")));
    doc.setLayerMaterial(l, QStringLiteral("white"));
    const auto ids = two(doc);
    doc.setMaterial({ids[1]}, QStringLiteral("glass"));
    QVERIFY(nfcad::document::save_nfcad(doc, path).isEmpty());
    Document back;
    QCOMPARE(nfcad::document::load_nfcad(back, path), QString());
    QCOMPARE(back.layer(l)->material, QStringLiteral("white"));
    QCOMPARE(back.layer(0)->material, QString());
    QCOMPARE(back.materialOf(*back.entity(ids[1])), QStringLiteral("glass"));
    QFile written(path);
    QVERIFY(written.open(QIODevice::ReadOnly));
    const QJsonObject root = QJsonDocument::fromJson(written.readAll()).object();
    QVERIFY(!root["layers"].toArray()[0].toObject().contains(QStringLiteral("material")));  // only when set
  }

  void propertiesChooseLayerAndMaterial() {
    Document doc;
    Selection selection;
    selection.attach(&doc);
    const LayerId l = doc.addLayer(layer(QStringLiteral("paint")));
    doc.setLayerMaterial(l, QStringLiteral("white"));
    const auto ids = two(doc);
    doc.setPluginMaterials(QStringLiteral("pathtracer"), {{QStringLiteral("glass"), QStringLiteral("glass"), {}},
                                                          {QStringLiteral("white"), QStringLiteral("diffuse"), {}}});
    nfcad::ui::PropertyPanel panel(&doc, &selection);
    selection.apply({{ids[0], {}}, {ids[1], {}}}, Selection::Mode::Replace);
    // the panel's current combo box (the old ones of a rebuild are deleted later)
    const auto choice = [&panel](const char* name) {
      QCoreApplication::sendPostedEvents(nullptr, QEvent::DeferredDelete);
      const auto boxes = panel.findChildren<QComboBox*>(QLatin1String(name));
      return boxes.size() == 1 ? boxes.front() : nullptr;
    };

    auto* layers = choice("layerChoice");
    auto* materials = choice("materialChoice");
    QVERIFY(layers != nullptr && materials != nullptr);
    QCOMPARE(layers->currentText(), QStringLiteral("Default"));
    QCOMPARE(materials->currentIndex(), 0);  // by layer
    QCOMPARE(materials->count(), 3);         // by layer, glass, white

    // both objects to the layer "paint": they take its material
    emit layers->activated(layers->findText(QStringLiteral("paint")));
    QTRY_COMPARE(doc.entity(ids[1])->layer, l);
    QCOMPARE(doc.materialOf(*doc.entity(ids[1])), QStringLiteral("white"));
    materials = choice("materialChoice");
    QVERIFY(materials != nullptr);
    QCOMPARE(materials->itemText(0), QStringLiteral("By layer (white)"));

    // a listed material for both, then a name typed in for one
    emit materials->activated(materials->findText(QStringLiteral("glass")));
    QTRY_COMPARE(doc.materialOf(*doc.entity(ids[0])), QStringLiteral("glass"));
    QCOMPARE(doc.materialOf(*doc.entity(ids[1])), QStringLiteral("glass"));
    selection.apply({{ids[0], {}}}, Selection::Mode::Replace);
    materials = choice("materialChoice");
    QVERIFY(materials != nullptr);
    QCOMPARE(materials->currentText(), QStringLiteral("glass"));
    materials->lineEdit()->setText(QStringLiteral("chrome"));
    emit materials->lineEdit()->editingFinished();
    QTRY_COMPARE(doc.materialOf(*doc.entity(ids[0])), QStringLiteral("chrome"));
    materials = choice("materialChoice");
    QVERIFY(materials != nullptr);
    QCOMPARE(materials->currentText(), QStringLiteral("chrome"));  // kept, though no plugin offers it

    // mixed: no entry chosen; "By layer" takes the own material away
    selection.apply({{ids[0], {}}, {ids[1], {}}}, Selection::Mode::Replace);
    materials = choice("materialChoice");
    QVERIFY(materials != nullptr);
    QCOMPARE(materials->currentIndex(), -1);
    emit materials->activated(0);
    QTRY_VERIFY(!doc.entity(ids[0])->attributes.contains(QStringLiteral("material")));
    QCOMPARE(doc.materialOf(*doc.entity(ids[0])), QStringLiteral("white"));
  }

  void panelLayerMaterial() {
    Document doc;
    Selection selection;
    selection.attach(&doc);
    nfcad::ui::LayerPanel panel(&doc, &selection);
    auto* tree = panel.findChild<QTreeWidget*>();
    QCOMPARE(tree->columnCount(), 4);
    doc.setLayerMaterial(0, QStringLiteral("white"));
    QCOMPARE(tree->topLevelItem(0)->text(3), QStringLiteral("white"));
  }

  void panel() {
    Document doc;
    Selection selection;
    selection.attach(&doc);
    nfcad::ui::LayerPanel panel(&doc, &selection);
    auto* tree = panel.findChild<QTreeWidget*>();
    auto* add = panel.findChild<QPushButton*>(QStringLiteral("newLayer"));
    auto* remove = panel.findChild<QPushButton*>(QStringLiteral("deleteLayer"));
    auto* current = panel.findChild<QPushButton*>(QStringLiteral("makeCurrent"));
    QVERIFY(tree != nullptr && add != nullptr && remove != nullptr && current != nullptr);

    add->click();  // an undo step
    QCOMPARE(tree->topLevelItemCount(), 2);
    QCOMPARE(doc.undoStack()->count(), 1);
    const auto l = static_cast<LayerId>(doc.layers()[1].id);

    tree->setCurrentItem(tree->topLevelItem(0));
    QVERIFY(!remove->isEnabled());  // Default cannot be deleted
    QVERIFY(!current->isEnabled());  // it is the current layer
    QVERIFY(tree->topLevelItem(0)->font(0).bold());

    tree->setCurrentItem(tree->topLevelItem(1));
    QVERIFY(remove->isEnabled() && current->isEnabled());
    current->click();
    QCOMPARE(doc.currentLayer(), l);
    QVERIFY(tree->topLevelItem(1)->font(0).bold());
    const auto ids = two(doc);
    QCOMPARE(doc.entity(ids[0])->layer, l);

    // lock by the check box of the second column
    QVERIFY(tree->model()->setData(tree->model()->index(1, 1), Qt::Checked, Qt::CheckStateRole));
    QTRY_VERIFY(doc.layer(l)->locked);
    // rename by editing the name
    tree->topLevelItem(1)->setText(0, QStringLiteral("Mounts"));
    QTRY_COMPARE(doc.layer(l)->name, QStringLiteral("Mounts"));

    // delete: the panel asks what happens to the objects
    QString asked;
    panel.ask_contents = [&asked](const QString& name, std::size_t n, LayerContents* contents) {
      asked = QStringLiteral("%1:%2").arg(name).arg(n);
      *contents = LayerContents::MoveToDefault;
      return true;
    };
    tree->setCurrentItem(tree->topLevelItem(1));
    remove->click();
    QCOMPARE(asked, QStringLiteral("Mounts:2"));
    QVERIFY(doc.layer(l) == nullptr);
    QCOMPARE(tree->topLevelItemCount(), 1);
    QCOMPARE(doc.entity(ids[0])->layer, LayerId{0});
    doc.undoStack()->undo();
    QCOMPARE(tree->topLevelItemCount(), 2);
    QCOMPARE(doc.entity(ids[0])->layer, l);
    // cancelled: nothing happens
    panel.ask_contents = [](const QString&, std::size_t, LayerContents*) { return false; };
    tree->setCurrentItem(tree->topLevelItem(1));
    remove->click();
    QVERIFY(doc.layer(l) != nullptr);
  }
};

QTEST_MAIN(TestLayers)
#include "test_layers.moc"
