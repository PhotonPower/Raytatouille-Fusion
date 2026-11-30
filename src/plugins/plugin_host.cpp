#include "plugins/plugin_host.hpp"

#include <QDir>
#include <QFile>
#include <QJsonDocument>
#include <QRegularExpression>
#include <QRandomGenerator>
#include <QTcpServer>
#include <QTcpSocket>
#include <QProcessEnvironment>
#include <QTimer>
#include <QUuid>
#include <algorithm>
#include <cmath>
#include <cstring>
#include <stdexcept>

#include "document/nfcad_io.hpp"
#include "kernel/geometry_ops.hpp"
#include "document/selection.hpp"
#include "results/result_io.hpp"
#include "results/result_store.hpp"

namespace nfcad::plugins {

namespace {

/// Reads an array file written by nfcad.arrays.write (little endian) and deletes it. Only files
/// directly inside `dir` (the host's private directory, NFCAD_ARRAY_DIR) are accepted: a faulty
/// plugin must not make CAD read or delete other files.
template <class T>
std::vector<T> read_array(const QJsonValue& descriptor, const QString& dir) {
  const QJsonObject d = descriptor.toObject();
  const QString path = d["file"].toString();
  const auto count = static_cast<std::size_t>(d["count"].toInteger());
  std::vector<T> out;
  if (path.isEmpty()) return out;
  const QFileInfo info(path);
  // the plugin builds the path from NFCAD_ARRAY_DIR, so the cleaned directory strings agree;
  // the canonical paths are compared as a fallback (symbolic links, 8.3 names on Windows)
  const QString parent = QDir::cleanPath(QDir::fromNativeSeparators(info.absolutePath()));
  const bool inside = parent == QDir::cleanPath(QDir::fromNativeSeparators(dir)) ||
                      QFileInfo(info.absolutePath()).canonicalFilePath() == QFileInfo(dir).canonicalFilePath();
  if (dir.isEmpty() || !info.fileName().startsWith(QLatin1String("nfcad-")) ||
      !info.fileName().endsWith(QLatin1String(".bin")) || !inside) {
    throw std::runtime_error("array file is not in the plugin's array directory");
  }
  QFile f(path);
  if (!f.open(QIODevice::ReadOnly)) throw std::runtime_error("cannot open array file " + path.toStdString());
  if (static_cast<std::size_t>(f.size()) < count * sizeof(T)) {
    throw std::runtime_error("array file too short");
  }
  out.resize(count);
  if (count > 0) {
    uchar* mem = f.map(0, static_cast<qint64>(count * sizeof(T)));
    if (mem != nullptr) {
      std::memcpy(out.data(), mem, count * sizeof(T));
      f.unmap(mem);
    } else {
      f.read(reinterpret_cast<char*>(out.data()), static_cast<qint64>(count * sizeof(T)));
    }
  }
  f.close();
  f.remove();
  return out;
}

QJsonObject entity_json(const document::Document& doc, const document::Entity& e) {
  const document::Layer* layer = doc.layer(e.layer);
  return {{"id", static_cast<qint64>(e.id)},
          {"name", e.name},
          {"group", static_cast<int>(e.group)},
          {"layer", static_cast<int>(e.layer)},
          // what an object without a material of its own takes (docs/plugin-api.md, "Materials")
          {"layer_material", layer != nullptr ? layer->material : QString()},
          {"attributes", QJsonObject::fromVariantMap(e.attributes)},
          {"geometry", document::geometry_to_json(*e.geometry)}};
}

std::optional<results::Range> range_of(const QJsonObject& args) {
  const QJsonArray r = args["range"].toArray();
  if (r.size() != 2) return std::nullopt;
  return results::Range{r[0].toDouble(), r[1].toDouble()};
}

QString id_text(const QJsonValue& v) { return v.isString() ? v.toString() : v.toVariant().toString(); }

/// Sets `fields` (the dialog fields a plugin describes) on the block `id` among `nodes`, inside
/// the groups `scope` names from `depth` on: a group id (its active variant) or {"group", "variant"}.
/// True if the block was found and its fields changed; an empty list removes them.
bool set_block_fields(QJsonArray& nodes, const QJsonArray& scope, qsizetype depth, const QString& id,
                      const QJsonArray& fields) {
  if (depth == scope.size()) {
    for (qsizetype k = 0; k < nodes.size(); ++k) {
      QJsonObject n = nodes[k].toObject();
      if (id_text(n["id"]) != id) continue;
      if (n["fields"].toArray() == fields) return false;
      if (fields.isEmpty()) {
        n.remove(QStringLiteral("fields"));
      } else {
        n["fields"] = fields;
      }
      nodes[k] = n;
      return true;
    }
    return false;
  }
  const QJsonValue step = scope[depth];
  const QString group = step.isObject() ? id_text(step.toObject()["group"]) : id_text(step);
  for (qsizetype k = 0; k < nodes.size(); ++k) {
    QJsonObject n = nodes[k].toObject();
    if (id_text(n["id"]) != group || !n.contains(QStringLiteral("variants"))) continue;
    const QString variant = step.toObject().contains(QStringLiteral("variant"))
                                ? step.toObject()["variant"].toString()
                                : n["variant"].toString();
    QJsonObject variants = n["variants"].toObject();
    QJsonObject body = variants[variant].toObject();
    QJsonArray inner = body["nodes"].toArray();
    if (!set_block_fields(inner, scope, depth + 1, id, fields)) return false;
    body["nodes"] = inner;
    variants[variant] = body;
    n["variants"] = variants;
    nodes[k] = n;
    return true;
  }
  return false;
}

}  // namespace

std::optional<Manifest> read_manifest(const QString& dir, QString* error) {
  auto fail = [&](const QString& m) -> std::optional<Manifest> {
    if (error != nullptr) *error = m;
    return std::nullopt;
  };
  QFile f(QDir(dir).filePath(QStringLiteral("plugin.json")));
  if (!f.open(QIODevice::ReadOnly)) return fail(QObject::tr("no plugin.json in %1").arg(dir));
  QJsonParseError pe;
  const QJsonObject o = QJsonDocument::fromJson(f.readAll(), &pe).object();
  if (pe.error != QJsonParseError::NoError) return fail(pe.errorString());
  Manifest m;
  m.id = o["id"].toString();
  m.name = o["name"].toString(m.id);
  m.version = o["version"].toString();
  m.api = o["api"].toInt();
  m.entry = o["entry"].toString();
  m.description = o["description"].toString();
  for (const QJsonValue& r : o["requires"].toArray()) m.requirements << r.toString().trimmed();
  m.update_url = o["update_url"].toString();
  for (const QJsonValue& t : o["previews"].toArray()) m.previews << t.toString();
  m.directory = QDir(dir).absolutePath();
  m.source_directory = m.directory;
  if (m.id.isEmpty() || m.entry.isEmpty()) return fail(QObject::tr("plugin.json needs 'id' and 'entry'"));
  // the id names the folder of an installed plugin
  static const QRegularExpression valid_id(QStringLiteral("^[a-z0-9][a-z0-9_.-]{0,63}$"));
  if (!valid_id.match(m.id).hasMatch()) {
    return fail(QObject::tr("plugin id '%1': use lower-case letters, digits, '_', '-', '.'").arg(m.id));
  }
  if (m.api != kPluginApiVersion) {
    return fail(QObject::tr("plugin API %1 is not supported (this version: %2)").arg(m.api).arg(kPluginApiVersion));
  }
  return m;
}

PluginHost::PluginHost(Manifest manifest, document::Document* doc, document::Selection* selection,
                       results::ResultStore* results, QObject* parent)
    : QObject(parent), manifest_(std::move(manifest)), doc_(doc), selection_(selection), results_(results) {}

PluginHost::~PluginHost() { stop(); }

QString PluginHost::arrayDir() const { return array_dir_ && array_dir_->isValid() ? array_dir_->path() : QString(); }

quint16 PluginHost::channelPort() const { return server_ != nullptr ? server_->serverPort() : 0; }

bool PluginHost::running() const { return process_ != nullptr && process_->state() != QProcess::NotRunning; }

void PluginHost::start(const QString& python, const QString& pythonpath) {
  if (running()) return;
  ready_ = false;
  stderr_.clear();
  // TCP on the loopback interface (full duplex on every platform); the token authenticates
  // the plugin process
  server_ = new QTcpServer(this);
  if (!server_->listen(QHostAddress::LocalHost, 0)) {
    emit failed(tr("cannot open the plugin channel: %1").arg(server_->errorString()));
    failPreviews(tr("cannot open the plugin channel: %1").arg(server_->errorString()));
    return;
  }
  connect(server_, &QTcpServer::newConnection, this, &PluginHost::onConnection);
  token_ = QUuid::createUuid().toByteArray(QUuid::Id128) + QByteArray::number(QRandomGenerator::system()->generate64(), 16);
  authenticated_ = false;

  process_ = new QProcess(this);
  QProcessEnvironment env = QProcessEnvironment::systemEnvironment();
  const QString sep = QDir::listSeparator();
  env.insert(QStringLiteral("PYTHONPATH"),
             pythonpath + (env.contains(QStringLiteral("PYTHONPATH")) ? sep + env.value(QStringLiteral("PYTHONPATH")) : QString()));
  env.insert(QStringLiteral("PYTHONUNBUFFERED"), QStringLiteral("1"));
  env.insert(QStringLiteral("NFCAD_TOKEN"), QString::fromLatin1(token_));  // not on the command line
  array_dir_ = std::make_unique<QTemporaryDir>(QDir::temp().filePath(QStringLiteral("nfcad-arrays-XXXXXX")));
  env.insert(QStringLiteral("NFCAD_ARRAY_DIR"), QDir::toNativeSeparators(array_dir_->path()));
  process_->setProcessEnvironment(env);
  process_->setWorkingDirectory(manifest_.directory);
  connect(process_, &QProcess::readyReadStandardError, this, [this] {
    const QString text = QString::fromUtf8(process_->readAllStandardError());
    stderr_ += text;
    for (const QString& line : text.split(QLatin1Char('\n'), Qt::SkipEmptyParts)) emit logLine(line);
  });
  connect(process_, &QProcess::readyReadStandardOutput, this, [this] {
    for (const QString& line : QString::fromUtf8(process_->readAllStandardOutput()).split(QLatin1Char('\n'), Qt::SkipEmptyParts)) {
      emit logLine(line);
    }
  });
  connect(process_, &QProcess::finished, this, &PluginHost::onProcessFinished);
  connect(process_, &QProcess::errorOccurred, this, [this](QProcess::ProcessError e) {
    if (e == QProcess::FailedToStart) {
      emit failed(tr("cannot start Python (%1): %2").arg(process_->program(), process_->errorString()));
      failPreviews(tr("cannot start Python (%1)").arg(process_->program()));
    }
  });
  process_->start(python, {QStringLiteral("-m"), QStringLiteral("nfcad.host"), QStringLiteral("--server"),
                           QStringLiteral("127.0.0.1:%1").arg(server_->serverPort()), QStringLiteral("--plugin"),
                           manifest_.directory});
}

void PluginHost::onConnection() {
  QTcpSocket* s = server_->nextPendingConnection();
  if (s == nullptr || socket_ != nullptr) {
    if (s != nullptr) s->abort();
    return;
  }
  socket_ = s;
  connect(s, &QTcpSocket::readyRead, this, &PluginHost::onReadyRead);
}

void PluginHost::onReadyRead() {
  buffer_ += socket_->readAll();
  qsizetype nl;
  while ((nl = buffer_.indexOf('\n')) >= 0) {
    const QByteArray line = buffer_.left(nl);
    buffer_.remove(0, nl + 1);
    QJsonParseError pe;
    const QJsonObject msg = QJsonDocument::fromJson(line, &pe).object();
    if (!authenticated_) {
      // the first line must carry the token of the process CAD started
      if (pe.error == QJsonParseError::NoError && msg["type"].toString() == QLatin1String("auth") &&
          msg["token"].toString().toLatin1() == token_) {
        authenticated_ = true;
        continue;
      }
      emit logLine(tr("rejected a connection without the correct token"));
      socket_->abort();
      socket_ = nullptr;
      buffer_.clear();
      return;
    }
    if (pe.error == QJsonParseError::NoError) handle(msg);
  }
}

void PluginHost::send(const QJsonObject& msg) {
  if (socket_ == nullptr) return;
  socket_->write(QJsonDocument(msg).toJson(QJsonDocument::Compact) + '\n');
  socket_->flush();
}

void PluginHost::reply(int rid, bool ok, const QJsonValue& result, const QString& error) {
  QJsonObject r{{"type", "reply"}, {"rid", rid}, {"ok", ok}};
  if (ok) {
    r["result"] = result;
  } else {
    r["error"] = error;
  }
  send(r);
}

void PluginHost::handle(const QJsonObject& msg) {
  const QString type = msg["type"].toString();
  if (type == QLatin1String("hello")) {
    actions_.clear();
    for (const QJsonValue& a : msg["actions"].toArray()) {
      const QJsonObject o = a.toObject();
      QStringList types;
      for (const QJsonValue& t : o["block_types"].toArray()) types << t.toString();
      actions_.push_back({o["id"].toString(), o["label"].toString(), o["description"].toString(),
                          o["on_workflow_edit"].toBool(), types, o["on_params_edit"].toBool()});
    }
    params_ = msg["params"].toArray();
    blocks_ = msg["blocks"].toArray();
    ready_ = true;
    emit readyChanged(true);
    sendPreviews();
    if (queued_) {
      const auto [action, params, target] = *queued_;
      queued_.reset();
      run(action, params, target);
    }
  } else if (type == QLatin1String("progress")) {
    emit progress(msg["job"].toInt(), msg["value"].toDouble(), msg["text"].toString());
  } else if (type == QLatin1String("log")) {
    for (const QString& line : msg["text"].toString().split(QLatin1Char('\n'), Qt::SkipEmptyParts)) emit logLine(line);
  } else if (type == QLatin1String("done")) {
    endJob(msg["job"].toInt(), msg["ok"].toBool(), msg["cancelled"].toBool(), msg["message"].toString(),
           msg["user_error"].toBool());
  } else if (type == QLatin1String("evaluated")) {
    emit evaluated(msg["rid"].toInt(), msg["response"].toObject());
  } else if (type == QLatin1String("previewed")) {
    const auto it = previews_.find(msg["rid"].toInt());
    if (it == previews_.end()) return;
    const Preview p = it->second;
    previews_.erase(it);
    if (p.context) p.done(msg["response"].toObject());
  } else if (type == QLatin1String("request") || type == QLatin1String("notify")) {
    const int rid = msg["rid"].toInt();
    if (type == QLatin1String("request") && router_ &&
        router_(this, rid, msg["method"].toString(), msg["args"].toObject())) {
      return;  // answered later (respond)
    }
    try {
      const QJsonValue result = request(msg["method"].toString(), msg["args"].toObject());
      if (type == QLatin1String("request")) reply(rid, true, result);
    } catch (const std::exception& e) {
      if (type == QLatin1String("request")) {
        reply(rid, false, {}, QString::fromUtf8(e.what()));
      } else {
        emit logLine(tr("notification failed: %1").arg(QString::fromUtf8(e.what())));
      }
    }
  }
}

QJsonValue PluginHost::request(const QString& method, const QJsonObject& args) {
  using document::EntityId;
  // a keyed result with a fingerprint is kept with the document: it now counts as modified
  const auto keep = [this](results::ResultId id, const QJsonObject& a) {
    const QString stamp = a["stamp"].toString();
    if (stamp.isEmpty() || a["key"].toString().isEmpty()) return;
    results_->setStamp(id, stamp);
    doc_->markKeptChanged();
  };
  if (method == QLatin1String("model.entities")) {
    QJsonArray out;
    std::vector<EntityId> ids;
    if (args["selection"].toBool() && selection_ != nullptr) {
      ids = selection_->entities();
    } else if (args.contains("ids")) {
      for (const QJsonValue& v : args["ids"].toArray()) ids.push_back(static_cast<EntityId>(v.toInteger()));
    } else {
      for (const auto& [id, e] : doc_->entities()) ids.push_back(id);
    }
    for (EntityId id : ids) {
      if (const document::Entity* e = doc_->entity(id)) out.append(entity_json(*doc_, *e));
    }
    return out;
  }
  if (method == QLatin1String("model.add")) {
    document::Entity e = document::make_entity(document::geometry_from_json(args["geometry"].toObject()),
                                               args["name"].toString());
    e.attributes = args["attributes"].toObject().toVariantMap();
    const auto group = static_cast<document::GroupId>(args["group"].toInteger());
    if (group != 0 && doc_->group(group) == nullptr) throw std::runtime_error("unknown group");
    e.group = group;
    const EntityId id = doc_->insert(std::move(e));  // live; one undo step at the end of the job
    added_.push_back(id);
    return static_cast<qint64>(id);
  }
  if (method == QLatin1String("model.export_step")) {  // bodies for a kernel (ADR 0010, W4: grating layers)
    std::vector<const document::Entity*> entities;
    for (const QJsonValue& v : args["ids"].toArray()) {
      const document::Entity* e = doc_->entity(static_cast<EntityId>(v.toInteger()));
      if (e == nullptr) throw std::runtime_error("unknown entity " + std::to_string(v.toInteger()));
      entities.push_back(e);
    }
    const QString path = args["path"].toString();
    if (path.isEmpty()) throw std::runtime_error("export_step: no path");
    const std::size_t written = kernel::export_step(path, entities);
    if (written != entities.size()) {
      throw std::runtime_error("export_step: only surfaces and shells can be written (" + std::to_string(written) +
                               " of " + std::to_string(entities.size()) + ")");
    }
    return static_cast<qint64>(written);
  }
  if (method == QLatin1String("model.remove")) {
    const auto id = static_cast<EntityId>(args["id"].toInteger());
    if (doc_->entity(id) == nullptr) throw std::runtime_error("unknown entity");
    document::Entity e = doc_->erase(id);
    if (const auto it = std::find(added_.begin(), added_.end(), id); it != added_.end()) {
      added_.erase(it);  // added and removed in the same run: nothing to undo
    } else {
      // the undo step restores the state before the run
      if (const auto g = original_geometry_.find(id); g != original_geometry_.end()) e.geometry = g->second;
      if (const auto a = original_attributes_.find(id); a != original_attributes_.end()) e.attributes = a->second;
      removed_.push_back(std::move(e));
    }
    original_geometry_.erase(id);
    original_attributes_.erase(id);
    return QJsonValue::Null;
  }
  if (method == QLatin1String("model.groups")) {
    QJsonArray out;
    for (const document::Group& g : doc_->groups()) {
      out.append(QJsonObject{{"id", static_cast<qint64>(g.id)}, {"name", g.name}, {"parent", static_cast<qint64>(g.parent)}});
    }
    return out;
  }
  if (method == QLatin1String("model.add_group")) {
    const auto parent = static_cast<document::GroupId>(args["parent"].toInteger());
    if (parent != 0 && doc_->group(parent) == nullptr) throw std::runtime_error("unknown parent group");
    const document::GroupId id = doc_->insertGroup({0, args["name"].toString(), parent, true});
    added_groups_.push_back(id);
    return static_cast<qint64>(id);
  }
  if (method == QLatin1String("model.remove_group")) {
    const auto id = static_cast<document::GroupId>(args["id"].toInteger());
    const document::Group* g = doc_->group(id);
    if (g == nullptr) throw std::runtime_error("unknown group");
    const bool has_children = std::any_of(doc_->groups().begin(), doc_->groups().end(),
                                          [id](const document::Group& o) { return o.parent == id; });
    if (has_children || !doc_->entitiesInGroup(id).empty()) throw std::runtime_error("group is not empty");
    const document::Group copy = *g;
    doc_->eraseGroup(id);
    if (const auto it = std::find(added_groups_.begin(), added_groups_.end(), id); it != added_groups_.end()) {
      added_groups_.erase(it);
    } else {
      removed_groups_.push_back(copy);
    }
    return QJsonValue::Null;
  }
  if (method == QLatin1String("model.replace")) {
    const auto id = static_cast<EntityId>(args["id"].toInteger());
    const document::Entity* e = doc_->entity(id);
    if (e == nullptr) throw std::runtime_error("unknown entity");
    auto g = std::make_shared<const document::Geometry>(document::geometry_from_json(args["geometry"].toObject()));
    const document::GeometryPtr old = doc_->setGeometry(id, std::move(g));
    original_geometry_.try_emplace(id, old);  // keep the state before the job
    return QJsonValue::Null;
  }
  if (method == QLatin1String("model.set_attribute")) {
    const auto id = static_cast<EntityId>(args["id"].toInteger());
    const document::Entity* e = doc_->entity(id);
    if (e == nullptr) throw std::runtime_error("unknown entity");
    original_attributes_.try_emplace(id, e->attributes);
    QVariantMap a = e->attributes;
    if (args["value"].isNull()) {
      a.remove(args["key"].toString());
    } else {
      a.insert(args["key"].toString(), args["value"].toVariant());
    }
    doc_->setEntityAttributes(id, a);
    return QJsonValue::Null;
  }
  if (method == QLatin1String("params.set")) {  // the plugin's own parameters (ADR 0010, W4a)
    QJsonObject values = doc_->pluginParameters(manifest_.id);
    const QJsonObject given = args["values"].toObject();
    QStringList known;
    for (const QJsonValue& p : params_) known << p.toObject()["name"].toString();
    for (auto it = given.begin(); it != given.end(); ++it) {
      if (!known.contains(it.key())) throw std::runtime_error(("no parameter " + it.key()).toStdString());
      values.insert(it.key(), it.value());
    }
    doc_->setPluginParameters(manifest_.id, values);
    emit doc_->pluginParametersSet(manifest_.id);
    return true;
  }
  if (method == QLatin1String("materials.set")) {  // the names Properties and Layers offer
    std::vector<document::MaterialEntry> list;
    for (const QJsonValue& v : args["materials"].toArray()) {
      const QJsonObject m = v.toObject();
      const QString name = (v.isString() ? v.toString() : m["name"].toString()).trimmed();
      if (!name.isEmpty()) list.push_back({name, m["kind"].toString(), manifest_.id});
    }
    doc_->setPluginMaterials(manifest_.id, std::move(list));
    return static_cast<int>(doc_->materials().size());
  }
  if (method == QLatin1String("params.of")) {  // another plugin's parameters, as its panel holds them (read only)
    return doc_->pluginParameters(args["plugin"].toString());
  }
  if (method == QLatin1String("workflow.get")) return doc_->workflow();
  if (method == QLatin1String("workflow.state")) {
    doc_->reportWorkflowState(args["states"].toObject());
    return QJsonValue::Null;
  }
  if (method == QLatin1String("workflow.status")) {
    doc_->reportWorkflowRunning(args["node"].toString());
    return QJsonValue::Null;
  }
  if (method == QLatin1String("workflow.set")) {
    // part of the run's undo step when the run changes the model (ADR Nachtrag 1); the checks
    // alone (diagnostics, plan) are none
    if (active_job_ && !original_workflow_) original_workflow_ = doc_->workflow();
    doc_->setWorkflow(args["workflow"].toObject());
    doc_->requestWorkflowShown();
    return QJsonValue::Null;
  }
  if (method == QLatin1String("workflow.fields")) {
    // the fields a plugin describes for its blocks' dialogs, set in the workflow as it is now:
    // nothing else changes, so plugins that follow an edit at the same time (and the user's
    // newer edits) are not overwritten; derived data – no undo step, the document not modified
    QJsonObject wf = doc_->workflow();
    QJsonObject model = wf["model"].toObject();
    QJsonArray nodes = model["nodes"].toArray();
    int changed = 0;
    for (const QJsonValue& v : args["blocks"].toArray()) {
      const QJsonObject b = v.toObject();
      changed += set_block_fields(nodes, b["scope"].toArray(), 0, id_text(b["block"]), b["fields"].toArray()) ? 1 : 0;
    }
    if (changed > 0) {
      model["nodes"] = nodes;
      wf["model"] = model;
      doc_->replaceWorkflow(wf);
    }
    return changed;
  }
  if (method == QLatin1String("results.create_set")) {
    return static_cast<qint64>(results_->createSet(args["name"].toString(), manifest_.id));
  }
  if (method == QLatin1String("results.lines")) {
    results::LineSet l;
    l.points = read_array<float>(args["points"], arrayDir());
    l.starts = read_array<std::uint32_t>(args["starts"], arrayDir());
    l.values = read_array<float>(args["values"], arrayDir());
    if (l.starts.empty() && !l.points.empty()) l.starts = {0, static_cast<std::uint32_t>(l.pointCount())};
    if (!l.starts.empty() && l.starts.back() > l.pointCount()) throw std::runtime_error("polyline starts beyond the points");
    l.colormap = results::colormap_from_name(args["colormap"].toString());
    l.unit = args["unit"].toString();
    l.on_top = args["on_top"].toBool(true);
    l.range = range_of(args);
    // a binding names parameters of this plugin that moving the drawing writes (result_edit.hpp)
    const QJsonObject binding = args["binding"].toObject();
    if (!binding.isEmpty()) {
      QStringList known;
      for (const QJsonValue& p : params_) known << p.toObject()["name"].toString();
      QStringList named = binding["points"].toObject().keys();
      for (const char* key : {"up_param", "roll_param"}) {
        if (const QString n = binding["view"].toObject()[QLatin1String(key)].toString(); !n.isEmpty()) named << n;
      }
      for (const QString& n : named) {
        if (!known.contains(n)) throw std::runtime_error(("binding: no parameter " + n).toStdString());
      }
    }
    const auto id = results_->addLines(static_cast<results::ResultId>(args["set"].toInteger()), args["name"].toString(),
                                       std::move(l), args["key"].toString());
    if (!binding.isEmpty()) results_->setBinding(id, binding);
    return static_cast<qint64>(id);
  }
  if (method == QLatin1String("results.field")) {
    results::FaceField f;
    f.entity = static_cast<EntityId>(args["entity"].toInteger());
    f.face = args["face"].toInt();
    f.width = args["width"].toInt();
    f.height = args["height"].toInt();
    f.values = read_array<float>(args["values"], arrayDir());
    if (f.width <= 0 || f.height <= 0 || f.values.size() != static_cast<std::size_t>(f.width) * static_cast<std::size_t>(f.height)) {
      throw std::runtime_error("field: values do not match width x height");
    }
    f.colormap = results::colormap_from_name(args["colormap"].toString());
    f.unit = args["unit"].toString();
    f.range = range_of(args);
    return static_cast<qint64>(results_->addField(static_cast<results::ResultId>(args["set"].toInteger()),
                                                  args["name"].toString(), std::move(f)));
  }
  if (method == QLatin1String("results.image")) {
    results::Image im;
    im.width = args["width"].toInt();
    im.height = args["height"].toInt();
    im.values = read_array<float>(args["values"], arrayDir());
    if (im.width <= 0 || im.height <= 0 ||
        im.values.size() != static_cast<std::size_t>(im.width) * static_cast<std::size_t>(im.height)) {
      throw std::runtime_error("image: values do not match width x height");
    }
    if (args.contains(QLatin1String("rgb"))) {  // a colour image: red, green, blue in 0 … 1 per pixel
      const std::vector<float> rgb = read_array<float>(args["rgb"], arrayDir());
      if (rgb.size() != 3 * im.values.size()) throw std::runtime_error("image: rgb does not match width x height x 3");
      im.rgb.resize(rgb.size());
      std::transform(rgb.begin(), rgb.end(), im.rgb.begin(), [](float v) {
        return static_cast<unsigned char>(std::isfinite(v) ? std::lround(255.0F * std::clamp(v, 0.0F, 1.0F)) : 0);
      });
    }
    const QJsonArray extent = args["extent"].toArray();
    if (extent.size() == 4) {
      im.x0 = extent[0].toDouble();
      im.x1 = extent[1].toDouble();
      im.y0 = extent[2].toDouble();
      im.y1 = extent[3].toDouble();
    } else {
      im.x1 = im.width;
      im.y1 = im.height;
    }
    if (!(im.x1 > im.x0) || !(im.y1 > im.y0)) throw std::runtime_error("image: empty extent");
    im.x_label = args["x_label"].toString();
    im.y_label = args["y_label"].toString();
    im.colormap = results::colormap_from_name(args["colormap"].toString());
    im.unit = args["unit"].toString();
    im.description = args["description"].toString();
    im.range = range_of(args);
    const auto id = results_->addImage(static_cast<results::ResultId>(args["set"].toInteger()),
                                       args["name"].toString(), std::move(im), args["key"].toString());
    keep(id, args);
    return static_cast<qint64>(id);
  }
  if (method == QLatin1String("results.curve")) {
    results::Curve c;
    for (const QJsonValue& v : args["x"].toArray()) c.x.push_back(v.toDouble());
    for (const QJsonValue& v : args["y"].toArray()) c.y.push_back(v.toDouble());
    c.x_label = args["x_label"].toString();
    c.y_label = args["y_label"].toString();
    const auto id = results_->addCurve(static_cast<results::ResultId>(args["set"].toInteger()),
                                       args["name"].toString(), std::move(c), args["key"].toString());
    keep(id, args);
    return static_cast<qint64>(id);
  }
  if (method == QLatin1String("results.table")) {
    results::Table t;
    for (const QJsonValue& c : args["columns"].toArray()) t.columns << c.toString();
    for (const QJsonValue& r : args["rows"].toArray()) {
      QStringList row;
      for (const QJsonValue& c : r.toArray()) row << c.toString();
      if (row.size() != t.columns.size()) throw std::runtime_error("table: a row does not match the columns");
      t.rows.push_back(row);
    }
    const auto id = results_->addTable(static_cast<results::ResultId>(args["set"].toInteger()),
                                       args["name"].toString(), std::move(t), args["key"].toString());
    keep(id, args);
    return static_cast<qint64>(id);
  }
  if (method == QLatin1String("results.bars")) {
    results::Bars b;
    for (const QJsonValue& l : args["labels"].toArray()) b.labels << l.toString();
    for (const QJsonValue& v : args["values"].toArray()) b.values.push_back(v.toDouble());
    if (static_cast<std::size_t>(b.labels.size()) != b.values.size()) {
      throw std::runtime_error("bars: labels and values differ in number");
    }
    b.y_label = args["y_label"].toString();
    const auto id = results_->addBars(static_cast<results::ResultId>(args["set"].toInteger()),
                                      args["name"].toString(), std::move(b), args["key"].toString());
    keep(id, args);
    return static_cast<qint64>(id);
  }
  if (method == QLatin1String("results.drawn")) {  // keys of the line drawings shown now (CAD 1.4)
    QJsonArray keys;
    for (const results::ResultItem* i : results_->visibleItems(results::ResultItem::Kind::Lines)) {
      if (!i->key.isEmpty() && !keys.contains(i->key)) keys.append(i->key);
    }
    return keys;
  }
  if (method == QLatin1String("results.stamps")) {  // fingerprints of the newest keyed results
    return results::result_stamps(*results_);
  }
  if (method == QLatin1String("results.append")) {
    results_->appendToCurve(static_cast<results::ResultId>(args["item"].toInteger()), args["x"].toDouble(),
                            args["y"].toDouble());
    return QJsonValue::Null;
  }
  throw std::runtime_error("unknown method " + method.toStdString());
}

int PluginHost::run(const QString& action, const QJsonObject& params, const QJsonObject& target) {
  if (active_job_) return 0;
  if (!ready_) {
    queued_ = std::make_tuple(action, params, target);  // sent when the plugin said hello
    return next_job_;
  }
  const int job = next_job_++;
  beginJob(job);
  QJsonArray selection;
  if (selection_ != nullptr) {
    for (document::EntityId id : selection_->entities()) selection.append(static_cast<qint64>(id));
  }
  QJsonObject msg{{"type", "run"}, {"job", job}, {"action", action}, {"params", params}, {"selection", selection}};
  if (!target.isEmpty()) msg["target"] = target;
  send(msg);
  return job;
}

void PluginHost::beginJob(int job) {
  active_job_ = job;
  original_workflow_.reset();
  original_geometry_.clear();
  original_attributes_.clear();
  added_.clear();
  removed_.clear();
  added_groups_.clear();
  removed_groups_.clear();
}

void PluginHost::endJob(int job, bool ok, bool cancelled, const QString& message, bool user_error) {
  if (!active_job_ || *active_job_ != job) return;
  active_job_.reset();
  // everything the run changed in the model is one undo step (also when cancelled)
  document::LiveChanges changes;
  changes.added = std::move(added_);
  changes.removed = std::move(removed_);
  changes.added_groups = std::move(added_groups_);
  changes.removed_groups = std::move(removed_groups_);
  changes.old_geometry.assign(original_geometry_.begin(), original_geometry_.end());
  changes.old_attributes.assign(original_attributes_.begin(), original_attributes_.end());
  changes.old_workflow = std::move(original_workflow_);
  original_workflow_.reset();
  doc_->recordApplied(manifest_.name, changes);
  original_geometry_.clear();
  original_attributes_.clear();
  added_.clear();
  removed_.clear();
  added_groups_.clear();
  removed_groups_.clear();
  emit finished(job, ok, cancelled, message, user_error);
}

void PluginHost::cancel(int grace_ms) {
  if (!active_job_) return;
  const int job = *active_job_;
  send({{"type", "cancel"}, {"job", job}});
  QTimer::singleShot(grace_ms, this, [this, job] {
    if (active_job_ && *active_job_ == job && running()) {
      emit logLine(tr("the plugin did not stop – terminating its process"));
      process_->kill();
    }
  });
}

void PluginHost::stop() {
  if (process_ != nullptr && running()) {
    send({{"type", "shutdown"}});
    if (!process_->waitForFinished(2000)) {
      process_->kill();
      process_->waitForFinished(1000);
    }
  }
}

void PluginHost::evaluate(int rid, const QJsonObject& request) {
  send({{"type", "evaluate"}, {"rid", rid}, {"request", request}});
}

void PluginHost::preview(const QJsonObject& request, QObject* context, std::function<void(const QJsonObject&)> done) {
  const int rid = next_preview_++;
  previews_[rid] = Preview{request, context, std::move(done)};
  if (ready_) sendPreviews();
}

void PluginHost::sendPreviews() {
  for (auto it = previews_.begin(); it != previews_.end();) {
    if (!it->second.context) {  // the dialog is gone: nothing to draw for
      it = previews_.erase(it);
      continue;
    }
    if (!it->second.sent) {
      send({{"type", "preview"}, {"rid", it->first}, {"request", it->second.request}});
      it->second.sent = true;
    }
    ++it;
  }
}

void PluginHost::failPreviews(const QString& why) {
  std::map<int, Preview> open;
  open.swap(previews_);
  for (auto& [rid, p] : open) {
    if (p.context) p.done(QJsonObject{{"ok", false}, {"error", why}});
  }
}

namespace {
bool matches(const QStringList& patterns, const QString& type) {
  for (const QString& p : patterns) {
    if (p == type || (p.endsWith(QLatin1Char('*')) && type.startsWith(p.chopped(1)))) return true;
  }
  return false;
}
}  // namespace

bool PluginHost::provides(const QString& type) const {
  for (const QJsonValue& b : blocks_) {
    if (b.toObject()["type"].toString() == type) return true;
  }
  return false;
}

bool PluginHost::draws(const QString& type) const { return matches(manifest_.previews, type); }

void PluginHost::onProcessFinished(int code, QProcess::ExitStatus status) {
  doc_->setPluginMaterials(manifest_.id, {});  // what it offered is not resolved any more
  emit stopped();
  failPreviews(tr("the plugin %1 stopped").arg(manifest_.name));
  const bool was_ready = ready_;
  ready_ = false;
  if (socket_ != nullptr) socket_->deleteLater();
  socket_ = nullptr;
  buffer_.clear();
  authenticated_ = false;
  if (server_ != nullptr) server_->deleteLater();
  server_ = nullptr;
  process_->deleteLater();
  process_ = nullptr;
  if (was_ready) emit readyChanged(false);
  if (active_job_) {
    endJob(*active_job_, false, false,
           tr("the plugin process ended (exit code %1)").arg(code));
  }
  if (status == QProcess::CrashExit || (code != 0 && !was_ready)) {
    emit failed(tr("plugin '%1' stopped (exit code %2)%3")
                    .arg(manifest_.name)
                    .arg(code)
                    .arg(stderr_.isEmpty() ? QString() : QStringLiteral(":\n") + stderr_.right(800)));
  }
}

}  // namespace nfcad::plugins
