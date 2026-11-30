#include <QApplication>
#include <QFile>
#include <QSet>
#include <QSvgRenderer>
#include <QSignalSpy>
#include <QTest>
#include <QToolButton>

#include "commands/command.hpp"
#include "ui/tool_box.hpp"
#include "ui/tool_catalog.hpp"

using nfcad::ui::ToolBox;
using nfcad::ui::ToolGroup;

class TestToolCatalog : public QObject {
  Q_OBJECT
 private slots:
  void idsAreUnique() {
    QSet<QString> ids;
    for (const auto& group : nfcad::ui::tool_catalog()) {
      QVERIFY(!group.tools.empty());
      for (const auto& tool : group.tools) {
        QVERIFY2(!ids.contains(tool.id), qPrintable(tool.id));
        ids.insert(tool.id);
      }
    }
  }

  void aliasesStartTheirCommand() {
    // the tooltip shows the alias to type (not a fake one-letter shortcut); it must start the
    // tool's command
    for (const auto& group : nfcad::ui::tool_catalog()) {
      for (const auto& tool : group.tools) {
        if (tool.id == QLatin1String("delete")) {  // the Edit menu's Delete, a real shortcut
          QVERIFY(tool.alias.isEmpty() && !tool.shortcut.isEmpty());
          continue;
        }
        QVERIFY2(!tool.alias.isEmpty(), qPrintable(tool.id));
        QVERIFY2(tool.shortcut.isEmpty(), qPrintable(tool.id));  // no unregistered shortcuts
        const auto cmd = nfcad::commands::create_command(tool.alias);
        QVERIFY2(cmd != nullptr, qPrintable(tool.alias));
        QCOMPARE(cmd->id(), tool.id);
        QVERIFY(nfcad::ui::tool_tip(tool).contains(QStringLiteral("Type: %1 + Enter").arg(tool.alias)));
      }
    }
    const auto& line = nfcad::ui::tool_catalog().front().tools[1];
    QCOMPARE(nfcad::ui::tool_tip(line), QStringLiteral("Line\nType: l + Enter"));
  }

  void appIconIsAResource() {
    // the window icon (main.cpp) comes from the resources of nfcad_gui
    QVERIFY(QFile::exists(QStringLiteral(":/app/raytatouille-fusion.svg")));
    QSvgRenderer svg(QStringLiteral(":/app/raytatouille-fusion.svg"));
    QVERIFY(svg.isValid());
    QCOMPARE(svg.defaultSize(), QSize(256, 256));
  }

  void groupCollapsesAndEmits() {
    ToolGroup group(nfcad::ui::tool_catalog().front());
    group.resize(150, 400);
    group.show();
    QVERIFY(group.isExpanded());
    QSignalSpy expanded(&group, &ToolGroup::expandedChanged);
    group.setExpanded(false);
    QCOMPARE(expanded.count(), 1);
    QVERIFY(!group.isExpanded());

    QSignalSpy triggered(&group, &ToolGroup::toolTriggered);
    group.setExpanded(true);
    auto* button = group.findChild<QToolButton*>(QStringLiteral("toolButton"));
    QVERIFY(button != nullptr);
    button->click();
    QCOMPARE(triggered.count(), 1);
  }

  void buttonsFlowBackWhenTheColumnNarrows() {
    // user report (Windows 11): widening the tool column put the icons in more columns, but
    // narrowing it again left them there – the grid's minimum width kept the column wide
    ToolBox box;
    box.resize(500, 600);
    box.show();
    QVERIFY(QTest::qWaitForWindowExposed(&box));
    auto* group = box.findChild<ToolGroup*>();
    QVERIFY(group != nullptr && group->isExpanded());
    const auto buttons = group->findChildren<QToolButton*>(QStringLiteral("toolButton"));
    QVERIFY(buttons.size() >= 6);
    const auto rows = [&] {
      QApplication::processEvents();
      QSet<int> ys;
      for (auto* b : buttons) ys.insert(b->y());
      return static_cast<int>(ys.size());
    };
    QTRY_COMPARE(rows(), 1);  // wide: one row
    box.resize(90, 600);
    QTRY_VERIFY(group->width() <= 90);
    QTRY_VERIFY(rows() >= 3);  // narrow again: two columns, several rows
    box.resize(500, 600);
    QTRY_COMPARE(rows(), 1);
  }
};

QTEST_MAIN(TestToolCatalog)
#include "test_tool_catalog.moc"
