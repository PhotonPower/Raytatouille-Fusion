#include <algorithm>
#include <memory>
#include <QJsonArray>
#include <QJsonObject>
#include <QSignalSpy>
#include <QStandardPaths>
#include <QTcpSocket>
#include <QTest>
#include <QUndoStack>
#include <nurbforge/nurbforge.hpp>

#include "document/document.hpp"
#include "kernel/step_import.hpp"
#include "document/selection.hpp"
#include "plugins/plugin_manager.hpp"
#include "results/result_store.hpp"

using namespace nfcad;

namespace {
QString find_python() {
  const QString env = qEnvironmentVariable("NFCAD_TEST_PYTHON");
  if (!env.isEmpty()) return env;
  for (const char* n : {"python3", "python"}) {
    const QString p = QStandardPaths::findExecutable(QString::fromLatin1(n));
    if (!p.isEmpty()) return p;
  }
  return {};
}
}  // namespace

class TestPluginHost : public QObject {
  Q_OBJECT
  document::Document doc_;
  document::Selection selection_;
  results::ResultStore results_;
  std::unique_ptr<plugins::PluginHost> host_;
  QString python_;

  bool waitFinished(QSignalSpy& spy, int ms = 20000) { return !spy.isEmpty() || spy.wait(ms); }

 private slots:
  void initTestCase() {
    python_ = find_python();
    if (python_.isEmpty()) QSKIP("no Python interpreter found");
    selection_.attach(&doc_);
    QString error;
    const auto m = plugins::read_manifest(QStringLiteral(NFCAD_TEST_PLUGIN_DIR), &error);
    QVERIFY2(m.has_value(), qPrintable(error));
    QCOMPARE(m->id, QStringLiteral("test"));
    host_ = std::make_unique<plugins::PluginHost>(*m, &doc_, &selection_, &results_);
    QSignalSpy ready(host_.get(), &plugins::PluginHost::readyChanged);
    QSignalSpy failed(host_.get(), &plugins::PluginHost::failed);
    host_->start(python_, plugins::PluginManager::nfcadPythonPath());
    QVERIFY2(ready.wait(20000), qPrintable(failed.isEmpty() ? QStringLiteral("timeout")
                                                            : failed.first().at(0).toString()));
    QCOMPARE(host_->actions().size(), std::size_t{16});
    QCOMPARE(host_->paramsSchema().size(), 5);
    QCOMPARE(host_->paramsSchema()[0].toObject()["name"].toString(), QStringLiteral("count"));  // order kept
  }

  void foreignConnectionsAreRejected() {
    QTcpSocket intruder;
    intruder.connectToHost(QHostAddress::LocalHost, host_->channelPort());
    QVERIFY(intruder.waitForConnected(5000));
    intruder.write("{\"type\":\"auth\",\"token\":\"wrong\"}\n{\"type\":\"request\",\"rid\":1,\"method\":\"model.entities\",\"args\":{}}\n");
    intruder.flush();
    QTRY_COMPARE_WITH_TIMEOUT(intruder.state(), QAbstractSocket::UnconnectedState, 5000);
    QVERIFY(intruder.readAll().isEmpty());  // no reply with model data
    QVERIFY(host_->ready());                // the real plugin keeps working
  }

  void manifestErrors() {
    QString error;
    QVERIFY(!plugins::read_manifest(QStringLiteral("/nonexistent"), &error));
    QVERIFY(!error.isEmpty());
  }

  void modelAndResultsOneUndoStep() {
    const auto ids = doc_.addEntities({document::make_entity(nf::make_line({0, 0, 0}, {1, 0, 0}), QStringLiteral("target"))},
                                      QStringLiteral("add"));
    selection_.apply({{ids[0], {}}}, document::Selection::Mode::Replace);
    QSignalSpy finished(host_.get(), &plugins::PluginHost::finished);
    QSignalSpy log(host_.get(), &plugins::PluginHost::logLine);
    QVERIFY(host_->run(QStringLiteral("model")) > 0);
    QVERIFY(waitFinished(finished));
    QVERIFY2(finished.first().at(1).toBool(), qPrintable(finished.first().at(3).toString()));
    QVERIFY(finished.first().at(3).toString().startsWith(QStringLiteral("new ")));
    // model changes
    QCOMPARE(doc_.entities().size(), std::size_t{2});
    const auto& line = std::get<nf::NurbsCurve>(*doc_.entity(ids[0])->geometry);
    QVERIFY(nf::distance(line.evaluate(line.domain_end()), {0, 0, 7}) < 1e-12);
    QCOMPARE(doc_.entity(ids[0])->attributes.value(QStringLiteral("rtt.role")).toString(), QStringLiteral("mirror"));
    // results (arrays through files)
    QCOMPARE(results_.sets().size(), std::size_t{1});
    const auto& items = results_.sets().front().items;
    QCOMPARE(items.size(), std::size_t{5});
    QCOMPARE(items[3].kind, results::ResultItem::Kind::Image);
    QCOMPARE(items[3].image->width, 3);
    QCOMPARE(items[3].image->x0, -1.5);
    QCOMPARE(items[3].image->value(2, 1), 5.0F);
    QCOMPARE(items[3].image->description, QStringLiteral("6 px"));
    QVERIFY(!items[3].image->coloured());
    // a colour image: three bytes per pixel in the order of the values, clamped to 0 … 1
    QCOMPARE(items[4].kind, results::ResultItem::Kind::Image);
    QCOMPARE(items[4].image->value(2, 1), 5.0F);
    const std::vector<unsigned char> rgb = {255, 0, 0, 0, 255, 0, 0, 0, 255, 128, 128, 128, 255, 0, 51, 255, 255, 255};
    QCOMPARE(items[4].image->rgb, rgb);
    QCOMPARE(items[0].lines->polylineCount(), std::size_t{2});
    QCOMPARE(items[0].lines->values.size(), std::size_t{4});
    QCOMPARE(items[0].key, QStringLiteral("test:rays"));  // a drawing bound to the parameter "where"
    QVERIFY(items[0].binding["points"].toObject().contains(QStringLiteral("where")));
    QCOMPARE(items[1].field->values.size(), std::size_t{6});
    QCOMPARE(items[2].curve->y.size(), std::size_t{2});  // incl. the appended point
    bool logged = false;
    for (const auto& l : log) logged = logged || l.at(0).toString().contains(QStringLiteral("hello from the plugin"));
    QVERIFY(logged);
    // one undo step reverts the whole run
    doc_.undoStack()->undo();
    QCOMPARE(doc_.entities().size(), std::size_t{1});
    const auto& orig = std::get<nf::NurbsCurve>(*doc_.entity(ids[0])->geometry);
    QVERIFY(nf::distance(orig.evaluate(orig.domain_end()), {1, 0, 0}) < 1e-12);
    QVERIFY(doc_.entity(ids[0])->attributes.isEmpty());
    doc_.undoStack()->redo();
    QCOMPARE(doc_.entities().size(), std::size_t{2});
  }

  void groupsAndRemovalOneUndoStep() {
    // after modelAndResultsOneUndoStep: "target" and "from plugin"
    QCOMPARE(doc_.entities().size(), std::size_t{2});
    const document::Entity* from_plugin = nullptr;
    for (const auto& [id, e] : doc_.entities()) from_plugin = e.name == QStringLiteral("from plugin") ? &e : from_plugin;
    QVERIFY(from_plugin != nullptr);
    const document::EntityId removed_id = from_plugin->id;
    const document::GeometryPtr removed_geometry = from_plugin->geometry;
    QSignalSpy finished(host_.get(), &plugins::PluginHost::finished);
    QVERIFY(host_->run(QStringLiteral("tree")) > 0);
    QVERIFY(waitFinished(finished));
    QVERIFY2(finished.first().at(1).toBool(), qPrintable(finished.first().at(3).toString()));
    QCOMPARE(doc_.groups().size(), std::size_t{2});
    QCOMPARE(doc_.entity(removed_id), nullptr);
    QCOMPARE(doc_.entities().size(), std::size_t{2});  // target + "in lens"
    const document::Entity* in_lens = nullptr;
    for (const auto& [id, e] : doc_.entities()) in_lens = e.name == QStringLiteral("in lens") ? &e : in_lens;
    QVERIFY(in_lens != nullptr);
    const document::GroupId lens = in_lens->group;
    QCOMPARE(doc_.group(lens)->name, QStringLiteral("lens"));
    QCOMPARE(doc_.group(doc_.group(lens)->parent)->name, QStringLiteral("system"));
    // one undo step: groups gone, the removed entity back with its geometry from before the run
    doc_.undoStack()->undo();
    QCOMPARE(doc_.groups().size(), std::size_t{0});
    QCOMPARE(doc_.entities().size(), std::size_t{2});
    QVERIFY(doc_.entity(removed_id) != nullptr);
    QVERIFY(doc_.entity(removed_id)->geometry == removed_geometry);
    doc_.undoStack()->redo();
    QCOMPARE(doc_.groups().size(), std::size_t{2});
    QCOMPARE(doc_.entity(removed_id), nullptr);
    QVERIFY(doc_.group(lens) != nullptr);  // same ids again
  }

  void parametersReachThePlugin() {
    QSignalSpy finished(host_.get(), &plugins::PluginHost::finished);
    // count from CAD as a JSON number, the rest defaults; types converted by nfcad.Param
    host_->run(QStringLiteral("echo"), QJsonObject{{"count", 7}, {"target", QJsonArray{42}}});
    QVERIFY(waitFinished(finished));
    QCOMPARE(finished.first().at(3).toString(), QStringLiteral("7|1.5|(1.0, 2.0, 3.0)|42|[1.0, 2.0]"));
  }

  void blockActionGetsItsTarget() {
    // an action with block types belongs in the context menu of such blocks and learns the block
    const auto a = std::find_if(host_->actions().begin(), host_->actions().end(),
                                [](const auto& x) { return x.id == QStringLiteral("on_block"); });
    QVERIFY(a != host_->actions().end());
    QCOMPARE(a->block_types, (QStringList{"demo.block", "demo.other"}));
    for (const auto& x : host_->actions()) {
      if (x.id != QStringLiteral("on_block")) QVERIFY(x.block_types.isEmpty());
    }
    QSignalSpy finished(host_.get(), &plugins::PluginHost::finished);
    host_->run(QStringLiteral("on_block"), {}, QJsonObject{{"block", "b1"}, {"scope", QJsonArray{"g1", "g2"}}});
    QVERIFY(waitFinished(finished));
    QCOMPARE(finished.first().at(3).toString(), QStringLiteral("b1|g1/g2"));
    finished.clear();
    host_->run(QStringLiteral("on_block"));  // without a target: empty
    QVERIFY(waitFinished(finished));
    QCOMPARE(finished.first().at(3).toString(), QStringLiteral("|"));
  }

  void pluginSetsItsParameters() {
    // ADR 0010, W4a: ctx.set_params writes the plugin's parameters into the document and tells
    // the panel; an unknown name is refused
    QSignalSpy finished(host_.get(), &plugins::PluginHost::finished);
    QSignalSpy told(&doc_, &document::Document::pluginParametersSet);
    QVERIFY(host_->run(QStringLiteral("set_params")) > 0);
    QVERIFY(waitFinished(finished));
    QCOMPARE(finished.first().at(3).toString(), QStringLiteral("9|refused: no parameter nonsense"));
    QCOMPARE(doc_.pluginParameters(QStringLiteral("test"))["count"].toInt(), 9);
    QCOMPARE(told.count(), 1);
    QCOMPARE(told.first().at(0).toString(), QStringLiteral("test"));
  }

  void keyedResultWithAFingerprintIsKept() {
    // ctx.image(..., key=, stamp=): the fingerprint is kept with the result and the document
    // counts as modified (it saves the result); ctx.result_stamps() gives it back
    QSignalSpy finished(host_.get(), &plugins::PluginHost::finished);
    doc_.markSaved();  // earlier tests changed the document
    QVERIFY(!doc_.isModified());
    QVERIFY(host_->run(QStringLiteral("kept_result")) > 0);
    QVERIFY(waitFinished(finished));
    QCOMPARE(finished.first().at(3).toString(), QStringLiteral("{'workflow:cam': 's1'}"));
    QVERIFY(doc_.isModified());
    doc_.markSaved();
  }

  void pluginReadsAnotherPluginsParameters() {
    // ctx.plugin_params: what another plugin's panel holds in the document (the workflow engine
    // takes the Raytracer's glass catalogues); {} for a plugin without values
    doc_.setPluginParameters(QStringLiteral("raytracer"),
                             QJsonObject{{"catalogs", QJsonArray{QStringLiteral("/a/b.agf")}}});
    QSignalSpy finished(host_.get(), &plugins::PluginHost::finished);
    QVERIFY(host_->run(QStringLiteral("other_params")) > 0);
    QVERIFY(waitFinished(finished));
    QCOMPARE(finished.first().at(3).toString(), QStringLiteral("['/a/b.agf']|{}"));
  }

  void pluginPublishesMaterials() {
    // ctx.set_materials (materials.set): the choices of Properties and Layers; the entities carry
    // their layer and its material; on_params_edit reaches CAD with the hello
    bool follows = false;
    for (const auto& a : host_->actions()) follows = follows || (a.id == QLatin1String("materials") && a.on_params_edit);
    QVERIFY(follows);
    const auto l = doc_.addLayer({0, QStringLiteral("paint"), QColor(Qt::red), true, false, QStringLiteral("white")});
    const auto ids = doc_.addEntities({document::make_entity(nf::Vec3{0, 0, 0})}, QStringLiteral("add"));
    doc_.assignLayer(ids, l);
    doc_.setMaterial(ids, QStringLiteral("glass"));
    selection_.apply({{ids[0], {}}}, document::Selection::Mode::Replace);
    QSignalSpy changed(&doc_, &document::Document::materialsChanged);
    QSignalSpy finished(host_.get(), &plugins::PluginHost::finished);
    QVERIFY(host_->run(QStringLiteral("materials")) > 0);
    QVERIFY(waitFinished(finished));
    QCOMPARE(finished.first().at(3).toString(), QStringLiteral("True|%1|white|glass").arg(l));
    QCOMPARE(changed.count(), 1);
    const auto offered = doc_.materials();
    QCOMPARE(static_cast<int>(offered.size()), 2);  // the blank name is dropped
    QCOMPARE(offered[0].name, QStringLiteral("glass"));
    QCOMPARE(offered[0].kind, QStringLiteral("glass"));
    QCOMPARE(offered[1].plugin, host_->manifest().id);
  }

  void pluginSeesWhatIsDrawn() {
    // ctx.drawn (results.drawn): keys of the visible line drawings, its own new one included
    QSignalSpy finished(host_.get(), &plugins::PluginHost::finished);
    QVERIFY(host_->run(QStringLiteral("drawn")) > 0);
    QVERIFY(waitFinished(finished));
    QVERIFY(finished.first().at(3).toString().split(QLatin1Char(',')).contains(QStringLiteral("demo:a")));
  }

  void pluginSetsOnlyTheFieldsOfBlocks() {
    // ctx.set_block_fields (workflow.fields): the dialog fields of blocks, also in every variant of
    // a group, set in the workflow as it is – nothing else, no undo step, the document unmodified
    const QJsonObject lens{{"id", "lens"}, {"type", "optics.thin_lens"}, {"params", QJsonObject{{"f", 50}}}};
    const QJsonObject group{{"id", "g"},
                            {"variant", "a"},
                            {"variants", QJsonObject{{"a", QJsonObject{{"nodes", QJsonArray{lens}}}},
                                                     {"b", QJsonObject{{"nodes", QJsonArray{lens}}}}}}};
    doc_.setWorkflow(QJsonObject{{"model", QJsonObject{{"nodes", QJsonArray{lens, group}}}}});
    doc_.markSaved();
    const int undo = doc_.undoStack()->count();
    QSignalSpy finished(host_.get(), &plugins::PluginHost::finished);
    QVERIFY(host_->run(QStringLiteral("block_fields")) > 0);
    QVERIFY(waitFinished(finished));
    QCOMPARE(finished.first().at(3).toString(), QStringLiteral("3|3|0"));  // three blocks; again: unchanged
    const QJsonArray nodes = doc_.workflow()["model"].toObject()["nodes"].toArray();
    QCOMPARE(nodes[0].toObject()["fields"].toArray().size(), 1);
    QCOMPARE(nodes[0].toObject()["params"].toObject()["f"].toInt(), 50);
    const QJsonObject variants = nodes[1].toObject()["variants"].toObject();
    for (const char* v : {"a", "b"}) {
      const QJsonObject inner = variants[QLatin1String(v)].toObject()["nodes"].toArray()[0].toObject();
      QCOMPARE(inner["fields"].toArray()[0].toObject()["group"].toString(), QStringLiteral("G"));
    }
    QVERIFY(!doc_.isModified());
    QCOMPARE(doc_.undoStack()->count(), undo);
  }

  void tablesAndBars() {
    // ADR 0010, W4a: ctx.table and ctx.bars; a row that does not match the columns is refused
    QSignalSpy finished(host_.get(), &plugins::PluginHost::finished);
    QVERIFY(host_->run(QStringLiteral("tables")) > 0);
    QVERIFY(waitFinished(finished));
    QVERIFY(finished.first().at(3).toString().contains(QStringLiteral("refused: table: a row does not match")));
    const auto tables = results_.visibleItems(results::ResultItem::Kind::Table);
    QCOMPARE(tables.size(), std::size_t{1});
    QCOMPARE(tables[0]->table->rows[0], (QStringList{"-1", "0.25"}));
    const auto bars = results_.visibleItems(results::ResultItem::Kind::Bars);
    QCOMPARE(bars.size(), std::size_t{1});
    QCOMPARE(bars[0]->bars->values, (std::vector<double>{0.25, 0.5}));
    QCOMPARE(bars[0]->bars->y_label, QStringLiteral("efficiency"));
  }

  void exportStep() {
    // ADR 0010, W4: ctx.export_step writes shells as STEP (named after the entities, in the given
    // order) for a kernel plugin; a curve among them is refused
    doc_.addEntities({document::make_entity(nf::make_box({0, 0, 0}, {1, 1, 1}), QStringLiteral("body_a")),
                      document::make_entity(nf::make_box({0, 0, 1}, {1, 1, 2}), QStringLiteral("body_b"))},
                     QStringLiteral("add"));
    QSignalSpy finished(host_.get(), &plugins::PluginHost::finished);
    QVERIFY(host_->run(QStringLiteral("export_step")) > 0);
    QVERIFY(waitFinished(finished));
    const QStringList parts = finished.first().at(3).toString().split(QLatin1Char('|'));
    QCOMPARE(parts.size(), 3);
    QCOMPARE(parts[0], QStringLiteral("2"));
    QVERIFY2(parts[2].contains(QStringLiteral("only surfaces and shells")), qPrintable(parts[2]));
    const auto read = kernel::import_step(parts[1]);
    QVERIFY2(read.error.isEmpty(), qPrintable(read.error));
    QCOMPARE(read.shells.size(), std::size_t{2});
    QCOMPARE(read.shells[0].name, QStringLiteral("body_a"));
    QCOMPARE(read.shells[1].name, QStringLiteral("body_b"));
    QVERIFY(std::abs(read.shells[1].shell.volume() - 2.0) < 1e-9);  // corner (0,0,1), edges 1 x 1 x 2
  }

  void cancel() {
    QSignalSpy finished(host_.get(), &plugins::PluginHost::finished);
    QVERIFY(host_->run(QStringLiteral("loop")) > 0);
    QTest::qWait(200);
    host_->cancel();
    QVERIFY(waitFinished(finished));
    QVERIFY(!finished.first().at(1).toBool());
    QVERIFY(finished.first().at(2).toBool());  // cancelled
    QVERIFY(host_->running());                 // the process survives a cancelled job
  }

  void userErrorIsAMessage() {
    QSignalSpy finished(host_.get(), &plugins::PluginHost::finished);
    QSignalSpy log(host_.get(), &plugins::PluginHost::logLine);
    QVERIFY(host_->run(QStringLiteral("needs_input")) > 0);
    QVERIFY(waitFinished(finished));
    QCOMPARE(finished.first().at(1).toBool(), false);
    QCOMPARE(finished.first().at(3).toString(), QStringLiteral("Choose a file first."));  // no type name
    QCOMPARE(finished.first().at(4).toBool(), true);
    for (const auto& l : log) QVERIFY(!l.at(0).toString().contains(QStringLiteral("Traceback")));
  }

  void pythonError() {
    QSignalSpy finished(host_.get(), &plugins::PluginHost::finished);
    host_->run(QStringLiteral("fail"));
    QVERIFY(waitFinished(finished));
    QVERIFY(!finished.first().at(1).toBool());
    QVERIFY(finished.first().at(3).toString().contains(QStringLiteral("deliberate")));
  }

  void previewsAreDrawnByThePlugin() {
    // docs/plugin-api.md, "Block previews": the manifest names the types, the plugin answers
    // in its own thread; errors, NaN and types it does not draw come back as such
    QVERIFY(host_->draws(QStringLiteral("demo.block")));
    QVERIFY(!host_->draws(QStringLiteral("rtt.section")));
    QObject context;
    QList<QJsonObject> answers;
    auto ask = [&](const QString& type) {
      const qsizetype before = answers.size();
      host_->preview(QJsonObject{{"node", QJsonObject{{"id", "b1"}, {"type", type}, {"params", QJsonObject{{"width", 0.25}}}}}},
                     &context, [&answers](const QJsonObject& a) { answers << a; });
      for (int waited = 0; answers.size() == before && waited < 20000; waited += 20) QTest::qWait(20);
      return answers.size() > before ? answers.back() : QJsonObject{{"error", "timeout"}};
    };
    QJsonObject a = ask(QStringLiteral("demo.block"));
    QVERIFY(a["ok"].toBool());
    QCOMPARE(a["drawing"].toObject()["title"].toString(), QStringLiteral("b1: width 0.25"));  // the dialog's value
    QCOMPARE(a["drawing"].toObject()["format"].toString(), QStringLiteral("nfcad-drawing"));
    a = ask(QStringLiteral("demo.fail"));
    QVERIFY(!a["ok"].toBool() && a["error"].toString().contains(QStringLiteral("deliberate")));
    a = ask(QStringLiteral("demo.nan"));
    QVERIFY(!a["ok"].toBool() && a["error"].toString().contains(QStringLiteral("ValueError")));
    a = ask(QStringLiteral("other.block"));
    QVERIFY(!a["ok"].toBool() && a["unsupported"].toBool());
    // who is asked: the provider by id, the plugin with the type among its blocks, a manifest
    const std::vector<plugins::PluginHost*> hosts{host_.get()};
    QCOMPARE(plugins::PluginManager::previewOrder(hosts, QStringLiteral("demo.x"), {}).size(), std::size_t{1});
    QCOMPARE(plugins::PluginManager::previewOrder(hosts, QStringLiteral("rtt.lens"), QStringLiteral("test")).size(), std::size_t{1});
    QVERIFY(plugins::PluginManager::previewOrder(hosts, QStringLiteral("rtt.lens"), QStringLiteral("raytracer")).empty());
    // the dialog is gone before the answer: nothing is called
    auto called = std::make_shared<bool>(false);
    {
      QObject gone;
      host_->preview(QJsonObject{{"node", QJsonObject{{"type", "demo.block"}}}}, &gone, [called](const QJsonObject&) { *called = true; });
    }
    QTest::qWait(500);
    QVERIFY(!*called);
    QCOMPARE(answers.size(), qsizetype{4});
  }

  void crashIsContained() {
    QSignalSpy finished(host_.get(), &plugins::PluginHost::finished);
    QSignalSpy failed(host_.get(), &plugins::PluginHost::failed);
    host_->run(QStringLiteral("crash"));
    QVERIFY(waitFinished(finished));
    QVERIFY(!finished.first().at(1).toBool());
    QVERIFY(finished.first().at(3).toString().contains(QStringLiteral("exit code 3")));
    QVERIFY(!host_->running());
    // the next run starts the process again
    QSignalSpy ready(host_.get(), &plugins::PluginHost::readyChanged);
    host_->start(python_, plugins::PluginManager::nfcadPythonPath());
    QVERIFY(ready.wait(20000));
  }

  void cleanupTestCase() {
    if (host_) host_->stop();
  }
};

QTEST_GUILESS_MAIN(TestPluginHost)
#include "test_plugin_host.moc"
