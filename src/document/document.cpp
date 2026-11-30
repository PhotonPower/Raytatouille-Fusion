#include "document/document.hpp"

#include <QJsonArray>
#include <QUndoCommand>
#include <algorithm>
#include <set>
#include <tuple>

namespace nfcad::document {

namespace {

Layer default_layer() { return {0, QObject::tr("Default"), QColor(190, 198, 210), true}; }

class AddEntitiesCommand : public QUndoCommand {
 public:
  AddEntitiesCommand(Document* doc, std::vector<Entity> entities, const QString& text)
      : QUndoCommand(text), doc_(doc), entities_(std::move(entities)) {}
  void redo() override {
    for (Entity& e : entities_) e.id = doc_->insert(e);
  }
  void undo() override {
    for (auto it = entities_.rbegin(); it != entities_.rend(); ++it) doc_->erase(it->id);
  }
  [[nodiscard]] std::vector<EntityId> ids() const {
    std::vector<EntityId> out;
    for (const Entity& e : entities_) out.push_back(e.id);
    return out;
  }

 private:
  Document* doc_;
  std::vector<Entity> entities_;
};

class RemoveEntitiesCommand : public QUndoCommand {
 public:
  RemoveEntitiesCommand(Document* doc, std::vector<EntityId> ids, const QString& text)
      : QUndoCommand(text), doc_(doc), ids_(std::move(ids)) {}
  void redo() override {
    removed_.clear();
    for (EntityId id : ids_) {
      if (doc_->entity(id) != nullptr) removed_.push_back(doc_->erase(id));
    }
  }
  void undo() override {
    for (auto it = removed_.rbegin(); it != removed_.rend(); ++it) doc_->insert(*it);
  }

 private:
  Document* doc_;
  std::vector<EntityId> ids_;
  std::vector<Entity> removed_;
};

class EditCommand : public QUndoCommand {
 public:
  EditCommand(Document* doc, Edit edit, const QString& text)
      : QUndoCommand(text), doc_(doc), edit_(std::move(edit)) {}
  void redo() override {
    removed_.clear();
    for (EntityId id : edit_.remove) {
      if (doc_->entity(id) != nullptr) removed_.push_back(doc_->erase(id));
    }
    old_.clear();
    for (auto& [id, g] : edit_.replace) old_.emplace_back(id, doc_->setGeometry(id, g));
    old_attributes_.clear();
    for (const auto& [id, a] : edit_.attributes) {
      if (const Entity* e = doc_->entity(id)) {
        old_attributes_.emplace_back(id, e->attributes);
        doc_->setEntityAttributes(id, a);
      }
    }
    for (Entity& e : edit_.add) e.id = doc_->insert(e);
  }
  void undo() override {
    for (auto it = edit_.add.rbegin(); it != edit_.add.rend(); ++it) doc_->erase(it->id);
    for (auto it = old_attributes_.rbegin(); it != old_attributes_.rend(); ++it) {
      doc_->setEntityAttributes(it->first, it->second);
    }
    for (auto it = old_.rbegin(); it != old_.rend(); ++it) doc_->setGeometry(it->first, it->second);
    for (auto it = removed_.rbegin(); it != removed_.rend(); ++it) doc_->insert(*it);
  }
  [[nodiscard]] std::vector<EntityId> added() const {
    std::vector<EntityId> out;
    for (const Entity& e : edit_.add) out.push_back(e.id);
    return out;
  }

 private:
  Document* doc_;
  Edit edit_;
  std::vector<Entity> removed_;
  std::vector<std::pair<EntityId, GeometryPtr>> old_;
  std::vector<std::pair<EntityId, QVariantMap>> old_attributes_;
};

class GroupCommand : public QUndoCommand {
 public:
  GroupCommand(Document* doc, Group group, std::vector<EntityId> ids)
      : QUndoCommand(QObject::tr("Group")), doc_(doc), group_(std::move(group)), ids_(std::move(ids)) {
    for (EntityId id : ids_) {
      const Entity* e = doc_->entity(id);
      old_.push_back(e != nullptr ? e->group : 0);
    }
  }
  void redo() override {
    group_.id = doc_->insertGroup(group_);
    for (EntityId id : ids_) doc_->setEntityGroup(id, group_.id);
  }
  void undo() override {
    for (std::size_t i = 0; i < ids_.size(); ++i) doc_->setEntityGroup(ids_[i], old_[i]);
    doc_->eraseGroup(group_.id);
  }
  [[nodiscard]] GroupId groupId() const { return group_.id; }

 private:
  Document* doc_;
  Group group_;
  std::vector<EntityId> ids_;
  std::vector<GroupId> old_;
};

class UngroupCommand : public QUndoCommand {
 public:
  UngroupCommand(Document* doc, Group group)
      : QUndoCommand(QObject::tr("Ungroup")), doc_(doc), group_(std::move(group)) {}
  void redo() override {
    members_.clear();
    subgroups_.clear();
    for (const auto& [id, e] : doc_->entities()) {
      if (e.group == group_.id) members_.push_back(id);
    }
    for (const Group& g : doc_->groups()) {
      if (g.parent == group_.id) subgroups_.push_back(g);
    }
    for (EntityId id : members_) doc_->setEntityGroup(id, group_.parent);
    for (Group g : subgroups_) {
      doc_->eraseGroup(g.id);
      g.parent = group_.parent;
      doc_->insertGroup(g);
    }
    doc_->eraseGroup(group_.id);
  }
  void undo() override {
    doc_->insertGroup(group_);
    for (const Group& g : subgroups_) {
      doc_->eraseGroup(g.id);
      doc_->insertGroup(g);
    }
    for (EntityId id : members_) doc_->setEntityGroup(id, group_.id);
  }

 private:
  Document* doc_;
  Group group_;
  std::vector<EntityId> members_;
  std::vector<Group> subgroups_;
};

class AttributeCommand : public QUndoCommand {
 public:
  AttributeCommand(Document* doc, EntityId id, QVariantMap before, QVariantMap after)
      : QUndoCommand(QObject::tr("Change attribute")), doc_(doc), id_(id),
        before_(std::move(before)), after_(std::move(after)) {}
  void redo() override { doc_->setEntityAttributes(id_, after_); }
  void undo() override { doc_->setEntityAttributes(id_, before_); }

 private:
  Document* doc_;
  EntityId id_;
  QVariantMap before_, after_;
};

class AppliedCommand : public QUndoCommand {
 public:
  AppliedCommand(Document* doc, const QString& text, std::vector<Entity> added, std::vector<Entity> removed,
                 std::vector<Group> added_groups, std::vector<Group> removed_groups,
                 std::vector<std::tuple<EntityId, GeometryPtr, GeometryPtr>> geometry,
                 std::vector<std::tuple<EntityId, QVariantMap, QVariantMap>> attributes,
                 std::optional<std::pair<QJsonObject, QJsonObject>> workflow = std::nullopt)
      : QUndoCommand(text), doc_(doc), added_(std::move(added)), removed_(std::move(removed)),
        added_groups_(std::move(added_groups)), removed_groups_(std::move(removed_groups)),
        geometry_(std::move(geometry)), attributes_(std::move(attributes)), workflow_(std::move(workflow)) {}
  void redo() override {
    if (first_) {  // already applied live
      first_ = false;
      return;
    }
    for (const Entity& e : removed_) doc_->erase(e.id);
    for (const Group& g : removed_groups_) doc_->eraseGroup(g.id);
    for (const Group& g : added_groups_) doc_->insertGroup(g);
    for (const Entity& e : added_) doc_->insert(e);
    for (const auto& [id, before, after] : geometry_) doc_->setGeometry(id, after);
    for (const auto& [id, before, after] : attributes_) doc_->setEntityAttributes(id, after);
    if (workflow_) doc_->replaceWorkflow(workflow_->second);
  }
  void undo() override {
    if (workflow_) doc_->replaceWorkflow(workflow_->first);
    for (const auto& [id, before, after] : attributes_) doc_->setEntityAttributes(id, before);
    for (const auto& [id, before, after] : geometry_) doc_->setGeometry(id, before);
    for (auto it = added_.rbegin(); it != added_.rend(); ++it) doc_->erase(it->id);
    for (auto it = added_groups_.rbegin(); it != added_groups_.rend(); ++it) doc_->eraseGroup(it->id);
    for (auto it = removed_groups_.rbegin(); it != removed_groups_.rend(); ++it) doc_->insertGroup(*it);
    for (const Entity& e : removed_) doc_->insert(e);
  }

 private:
  Document* doc_;
  bool first_ = true;
  std::vector<Entity> added_;
  std::vector<Entity> removed_;
  std::vector<Group> added_groups_;
  std::vector<Group> removed_groups_;
  std::vector<std::tuple<EntityId, GeometryPtr, GeometryPtr>> geometry_;
  std::vector<std::tuple<EntityId, QVariantMap, QVariantMap>> attributes_;
  std::optional<std::pair<QJsonObject, QJsonObject>> workflow_;  ///< before, after
};

class AssignLayerCommand : public QUndoCommand {
 public:
  AssignLayerCommand(Document* doc, std::vector<EntityId> ids, LayerId layer)
      : QUndoCommand(QObject::tr("Change layer")), doc_(doc), ids_(std::move(ids)), layer_(layer) {
    for (EntityId id : ids_) {
      const Entity* e = doc_->entity(id);
      old_.push_back(e != nullptr ? e->layer : 0);
    }
  }
  void redo() override {
    for (EntityId id : ids_) doc_->setEntityLayer(id, layer_);
  }
  void undo() override {
    for (std::size_t i = 0; i < ids_.size(); ++i) doc_->setEntityLayer(ids_[i], old_[i]);
  }

 private:
  Document* doc_;
  std::vector<EntityId> ids_;
  std::vector<LayerId> old_;
  LayerId layer_;
};

class AddLayerCommand : public QUndoCommand {
 public:
  AddLayerCommand(Document* doc, Layer layer)
      : QUndoCommand(QObject::tr("New layer")), doc_(doc), layer_(std::move(layer)) {}
  void redo() override { layer_.id = doc_->insertLayer(layer_); }
  void undo() override { doc_->eraseLayer(layer_.id); }
  [[nodiscard]] LayerId layerId() const { return layer_.id; }

 private:
  Document* doc_;
  Layer layer_;
};

class ChangeLayerCommand : public QUndoCommand {
 public:
  ChangeLayerCommand(Document* doc, const QString& text, const Layer& before, const Layer& after)
      : QUndoCommand(text), doc_(doc), before_(before), after_(after) {}
  void redo() override { doc_->changeLayer(after_.id, after_.name, after_.color, after_.material); }
  void undo() override { doc_->changeLayer(before_.id, before_.name, before_.color, before_.material); }

 private:
  Document* doc_;
  Layer before_;
  Layer after_;
};

class RemoveLayerCommand : public QUndoCommand {
 public:
  RemoveLayerCommand(Document* doc, Layer layer, int index, bool current)
      : QUndoCommand(QObject::tr("Delete layer")), doc_(doc), layer_(std::move(layer)), index_(index),
        current_(current) {}
  void redo() override { doc_->eraseLayer(layer_.id); }
  void undo() override {
    doc_->insertLayer(layer_, index_);
    if (current_) doc_->restoreCurrentLayer(layer_.id);
  }

 private:
  Document* doc_;
  Layer layer_;
  int index_;
  bool current_;
};

class RenameGroupCommand : public QUndoCommand {
 public:
  RenameGroupCommand(Document* doc, GroupId id, QString before, QString after)
      : QUndoCommand(QObject::tr("Rename group")), doc_(doc), id_(id), before_(std::move(before)),
        after_(std::move(after)) {}
  void redo() override { doc_->setGroupName(id_, after_); }
  void undo() override { doc_->setGroupName(id_, before_); }

 private:
  Document* doc_;
  GroupId id_;
  QString before_, after_;
};

class WorkflowCommand : public QUndoCommand {
 public:
  WorkflowCommand(Document* doc, const QString& text, QJsonObject before, QJsonObject after)
      : QUndoCommand(text), doc_(doc), before_(std::move(before)), after_(std::move(after)) {}
  void redo() override { doc_->replaceWorkflow(after_); }
  void undo() override { doc_->replaceWorkflow(before_); }

 private:
  Document* doc_;
  QJsonObject before_, after_;
};

}  // namespace

Document::Document(QObject* parent) : QObject(parent) { layers_.push_back(default_layer()); }

const Entity* Document::entity(EntityId id) const {
  const auto it = entities_.find(id);
  return it == entities_.end() ? nullptr : &it->second;
}

const Layer* Document::layer(LayerId id) const {
  const auto it = std::find_if(layers_.begin(), layers_.end(),
                               [id](const Layer& l) { return l.id == id; });
  return it == layers_.end() ? nullptr : &*it;
}

QColor Document::displayColor(const Entity& e) const {
  if (e.color) return *e.color;
  const Layer* l = layer(e.layer);
  return l != nullptr ? l->color : default_layer().color;
}

bool Document::isDisplayed(const Entity& e) const {
  const Layer* l = layer(e.layer);
  return e.visible && (l == nullptr || l->visible) && !groupHidden(e.group);
}

bool Document::isLocked(const Entity& e) const {
  const Layer* l = layer(e.layer);
  return l != nullptr && l->locked;
}

bool Document::isLocked(EntityId id) const {
  const Entity* e = entity(id);
  return e != nullptr && isLocked(*e);
}

std::size_t Document::entityCount(LayerId layer) const {
  return static_cast<std::size_t>(std::count_if(entities_.begin(), entities_.end(),
                                                [layer](const auto& kv) { return kv.second.layer == layer; }));
}

const Group* Document::group(GroupId id) const {
  const auto it = std::find_if(groups_.begin(), groups_.end(), [id](const Group& g) { return g.id == id; });
  return it == groups_.end() ? nullptr : &*it;
}

bool Document::groupHidden(GroupId id) const {
  for (int depth = 0; id != 0 && depth < 1000; ++depth) {  // depth guard against cycles
    const Group* g = group(id);
    if (g == nullptr) return false;
    if (!g->visible) return true;
    id = g->parent;
  }
  return false;
}

std::vector<EntityId> Document::entitiesInGroup(GroupId id) const {
  auto inside = [&](GroupId g) {
    for (int depth = 0; g != 0 && depth < 1000; ++depth) {
      if (g == id) return true;
      const Group* gr = group(g);
      g = gr != nullptr ? gr->parent : 0;
    }
    return false;
  };
  std::vector<EntityId> out;
  for (const auto& [eid, e] : entities_) {
    if (inside(e.group)) out.push_back(eid);
  }
  return out;
}

GroupId Document::groupEntities(const std::vector<EntityId>& ids, const QString& name, GroupId parent) {
  Group g;
  g.name = name;
  g.parent = group(parent) != nullptr ? parent : 0;
  auto* cmd = new GroupCommand(this, g, ids);
  undo_.push(cmd);
  return cmd->groupId();
}

void Document::ungroup(GroupId id) {
  if (const Group* g = group(id)) undo_.push(new UngroupCommand(this, *g));
}

void Document::renameGroup(GroupId id, const QString& name) {
  const Group* g = group(id);
  if (g == nullptr || g->name == name) return;
  undo_.push(new RenameGroupCommand(this, id, g->name, name));
}

void Document::setGroupName(GroupId id, const QString& name) {
  for (Group& g : groups_) {
    if (g.id == id && g.name != name) {
      g.name = name;
      emit groupsChanged();
    }
  }
}

void Document::setEntityVisible(EntityId id, bool visible) {
  const auto it = entities_.find(id);
  if (it == entities_.end() || it->second.visible == visible) return;
  it->second.visible = visible;
  ++it->second.revision;
  markDirty();
  emit entityChanged(id);
}

void Document::setGroupVisible(GroupId id, bool visible) {
  for (Group& g : groups_) {
    if (g.id == id && g.visible != visible) {
      g.visible = visible;
      markDirty();
      touchEntities(entitiesInGroup(id));
      emit groupsChanged();
    }
  }
}

void Document::isolate(const std::vector<EntityId>& ids) {
  const std::set<EntityId> keep(ids.begin(), ids.end());
  bool changed = false;
  for (Group& g : groups_) {  // keep the path to the isolated objects open
    changed = changed || !g.visible;
    g.visible = true;
  }
  for (auto& [id, e] : entities_) {
    const bool v = keep.contains(id);
    if (e.visible != v) {
      e.visible = v;
      ++e.revision;
      changed = true;
    }
  }
  if (changed) markDirty();
  touchEntities([this] {
    std::vector<EntityId> all;
    for (const auto& [id, e] : entities_) all.push_back(id);
    return all;
  }());
  emit groupsChanged();
}

std::size_t Document::showHiddenEntities() {
  std::vector<EntityId> shown;
  for (auto& [id, e] : entities_) {
    if (e.visible) continue;
    e.visible = true;
    ++e.revision;
    shown.push_back(id);
  }
  if (!shown.empty()) markDirty();
  touchEntities(shown);
  return shown.size();
}

void Document::showAll() {
  bool changed = false;
  for (Group& g : groups_) {
    changed = changed || !g.visible;
    g.visible = true;
  }
  for (Layer& l : layers_) {
    changed = changed || !l.visible;
    l.visible = true;
  }
  std::vector<EntityId> all;
  for (auto& [id, e] : entities_) {
    changed = changed || !e.visible;
    e.visible = true;
    ++e.revision;
    all.push_back(id);
  }
  if (changed) markDirty();
  touchEntities(all);
  emit groupsChanged();
  emit layersChanged();
}

void Document::setAttribute(EntityId id, const QString& key, const QVariant& value) {
  const Entity* e = entity(id);
  if (e == nullptr) return;
  QVariantMap after = e->attributes;
  if (value.isValid() && !value.isNull()) {
    if (after.value(key) == value) return;
    after.insert(key, value);
  } else {
    if (!after.contains(key)) return;
    after.remove(key);
  }
  undo_.push(new AttributeCommand(this, id, e->attributes, after));
}

void Document::setMaterial(const std::vector<EntityId>& ids, const QString& material) {
  const QString m = material.trimmed();
  Edit edit;
  for (EntityId id : ids) {
    const Entity* e = entity(id);
    if (e == nullptr) continue;
    QVariantMap after = e->attributes;
    after.remove(QStringLiteral("pt.material"));  // the Path Tracer's key before 1.4
    if (m.isEmpty()) {
      after.remove(kMaterialAttribute);
    } else {
      after.insert(kMaterialAttribute, m);
    }
    if (after != e->attributes) edit.attributes.emplace_back(id, std::move(after));
  }
  if (edit.empty()) return;
  apply(std::move(edit), m.isEmpty() ? tr("Material by layer") : tr("Material %1").arg(m));
}

QString Document::materialOf(const Entity& e, bool* own) const {
  QString m = e.attributes.value(kMaterialAttribute).toString().trimmed();
  if (m.isEmpty()) m = e.attributes.value(QStringLiteral("pt.material")).toString().trimmed();
  if (own != nullptr) *own = !m.isEmpty();
  if (!m.isEmpty()) return m;
  const Layer* l = layer(e.layer);
  return l != nullptr ? l->material : QString();
}

std::vector<MaterialEntry> Document::materials() const {
  std::map<QString, MaterialEntry> by_name;
  for (const auto& [plugin, list] : plugin_materials_) {
    for (const MaterialEntry& m : list) by_name.try_emplace(m.name, m);
  }
  std::vector<MaterialEntry> out;
  out.reserve(by_name.size());
  for (auto& [name, m] : by_name) out.push_back(std::move(m));
  return out;
}

void Document::setPluginMaterials(const QString& plugin, std::vector<MaterialEntry> materials) {
  for (MaterialEntry& m : materials) m.plugin = plugin;
  const auto it = plugin_materials_.find(plugin);
  const bool same = it != plugin_materials_.end() ? std::equal(it->second.begin(), it->second.end(),
                                                                materials.begin(), materials.end(),
                                                                [](const MaterialEntry& a, const MaterialEntry& b) {
                                                                  return a.name == b.name && a.kind == b.kind;
                                                                })
                                                  : materials.empty();
  if (same) return;
  if (materials.empty()) {
    plugin_materials_.erase(plugin);
  } else {
    plugin_materials_[plugin] = std::move(materials);
  }
  emit materialsChanged();
}

GroupId Document::insertGroup(Group g) {
  GroupId next = 1;
  for (const Group& o : groups_) next = std::max(next, o.id + 1);
  if (g.id == 0 || group(g.id) != nullptr) g.id = next;
  groups_.push_back(g);
  emit groupsChanged();
  return g.id;
}

void Document::eraseGroup(GroupId id) {
  std::erase_if(groups_, [id](const Group& g) { return g.id == id; });
  emit groupsChanged();
}

void Document::setEntityGroup(EntityId id, GroupId group) {
  const auto it = entities_.find(id);
  if (it == entities_.end() || it->second.group == group) return;
  it->second.group = group;
  ++it->second.revision;
  emit entityChanged(id);
  emit groupsChanged();
}

void Document::setEntityAttributes(EntityId id, QVariantMap attributes) {
  const auto it = entities_.find(id);
  if (it == entities_.end()) return;
  it->second.attributes = std::move(attributes);
  ++it->second.revision;
  emit entityChanged(id);
}

void Document::touchEntities(const std::vector<EntityId>& ids) {
  for (EntityId id : ids) {
    if (entities_.contains(id)) emit entityChanged(id);
  }
}

LayerId Document::resolveLayer(LayerId layer) const {
  if (layer == kCurrentLayer) layer = current_layer_;
  return this->layer(layer) != nullptr ? layer : 0;
}

std::vector<EntityId> Document::addEntities(std::vector<Entity> entities, const QString& text) {
  // new objects go to the current layer (fixed here, so that a redo puts them back on the same one)
  for (Entity& e : entities) e.layer = resolveLayer(e.layer);
  auto* cmd = new AddEntitiesCommand(this, std::move(entities), text);
  undo_.push(cmd);  // runs redo()
  return cmd->ids();
}

void Document::removeEntities(const std::vector<EntityId>& ids, const QString& text) {
  undo_.push(new RemoveEntitiesCommand(this, ids, text));
}

EntityId Document::insert(Entity e) {
  if (e.id == 0) e.id = next_id_++;
  next_id_ = std::max(next_id_, e.id + 1);
  e.layer = resolveLayer(e.layer);  // a plugin's new object: the current layer
  const EntityId id = e.id;
  entities_.insert_or_assign(id, std::move(e));
  emit entityAdded(id);
  return id;
}

Entity Document::erase(EntityId id) {
  auto node = entities_.extract(id);
  if (node.empty()) return {};
  emit entityRemoved(id);
  return std::move(node.mapped());
}

std::vector<EntityId> Document::apply(Edit edit, const QString& text) {
  if (edit.empty()) return {};
  for (Entity& e : edit.add) e.layer = resolveLayer(e.layer);
  auto* cmd = new EditCommand(this, std::move(edit), text);
  undo_.push(cmd);
  return cmd->added();
}

void Document::markSaved() {
  undo_.setClean();
  if (settings_dirty_) {
    settings_dirty_ = false;
    emit modificationChanged(isModified());
  }
}

void Document::setPluginParameters(const QString& plugin, const QJsonObject& values) {
  if (plugin_parameters_.value(plugin).toObject() == values) return;
  plugin_parameters_.insert(plugin, values);
  if (!settings_dirty_) {
    settings_dirty_ = true;
    emit modificationChanged(true);
  }
  emit pluginParametersChanged(plugin);
}

void Document::setAllPluginParameters(const QJsonObject& all) { plugin_parameters_ = all; }

void Document::markKeptChanged() { markDirty(); }

void Document::markDirty() {
  if (!settings_dirty_) {
    settings_dirty_ = true;
    emit modificationChanged(true);
  }
}

void Document::setWorkflow(const QJsonObject& workflow) {
  if (workflow_ == workflow) return;
  workflow_ = workflow;
  markDirty();
  emit workflowChanged();
}

void Document::editWorkflow(const QJsonObject& workflow, const QString& text) {
  if (workflow_ == workflow) return;
  undo_.push(new WorkflowCommand(this, text.isEmpty() ? tr("Edit node workflow") : text, workflow_, workflow));
}

void Document::replaceWorkflow(const QJsonObject& workflow) {
  if (workflow_ == workflow) return;
  workflow_ = workflow;
  emit workflowChanged();
}

void Document::recordApplied(const QString& text, const LiveChanges& changes) {
  std::vector<Entity> add;
  for (EntityId id : changes.added) {
    if (const Entity* e = entity(id)) add.push_back(*e);
  }
  std::vector<Group> groups;
  for (GroupId id : changes.added_groups) {
    if (const Group* g = group(id)) groups.push_back(*g);
  }
  std::vector<std::tuple<EntityId, GeometryPtr, GeometryPtr>> geometry;
  for (const auto& [id, before] : changes.old_geometry) {
    if (const Entity* e = entity(id)) geometry.emplace_back(id, before, e->geometry);
  }
  std::vector<std::tuple<EntityId, QVariantMap, QVariantMap>> attributes;
  for (const auto& [id, before] : changes.old_attributes) {
    if (const Entity* e = entity(id)) attributes.emplace_back(id, before, e->attributes);
  }
  std::optional<std::pair<QJsonObject, QJsonObject>> workflow;
  if (changes.old_workflow) {  // only a change of the model / graph itself (not of the checks)
    // what a plugin derives for the editor (fields, the sockets and ports it fills in) is no edit
    auto content = [](const QJsonObject& w) {
      QJsonObject model = w["model"].toObject();
      QJsonArray nodes;
      for (const QJsonValue& v : model["nodes"].toArray()) {
        QJsonObject n = v.toObject();
        for (const char* key : {"fields", "sockets", "ports"}) n.remove(QLatin1String(key));
        nodes.append(n);
      }
      model["nodes"] = nodes;
      return QJsonObject{{"model", model}, {"graph", w["graph"]}};
    };
    if (content(*changes.old_workflow) != content(workflow_)) workflow.emplace(*changes.old_workflow, workflow_);
  }
  if (add.empty() && groups.empty() && changes.removed.empty() && changes.removed_groups.empty() &&
      geometry.empty() && attributes.empty() && !workflow) {
    return;
  }
  undo_.push(new AppliedCommand(this, text, std::move(add), changes.removed, std::move(groups),
                                changes.removed_groups, std::move(geometry), std::move(attributes),
                                std::move(workflow)));
}

GeometryPtr Document::setGeometry(EntityId id, GeometryPtr geometry) {
  const auto it = entities_.find(id);
  if (it == entities_.end()) return {};
  GeometryPtr old = std::exchange(it->second.geometry, std::move(geometry));
  ++it->second.revision;
  emit entityChanged(id);
  return old;
}

void Document::assignLayer(const std::vector<EntityId>& ids, LayerId layer) {
  if (ids.empty() || this->layer(layer) == nullptr) return;
  undo_.push(new AssignLayerCommand(this, ids, layer));
}

void Document::setEntityLayer(EntityId id, LayerId layer) {
  const auto it = entities_.find(id);
  if (it == entities_.end() || it->second.layer == layer) return;
  it->second.layer = layer;
  ++it->second.revision;
  emit entityChanged(id);
}

LayerId Document::addLayer(Layer layer) {
  auto* cmd = new AddLayerCommand(this, std::move(layer));
  undo_.push(cmd);
  return cmd->layerId();
}

void Document::renameLayer(LayerId id, const QString& name) {
  const Layer* l = layer(id);
  if (l == nullptr || l->name == name || name.isEmpty()) return;
  Layer after = *l;
  after.name = name;
  undo_.push(new ChangeLayerCommand(this, tr("Rename layer"), *l, after));
}

void Document::setLayerColor(LayerId id, const QColor& color) {
  const Layer* l = layer(id);
  if (l == nullptr || l->color == color || !color.isValid()) return;
  Layer after = *l;
  after.color = color;
  undo_.push(new ChangeLayerCommand(this, tr("Layer colour"), *l, after));
}

void Document::setLayerMaterial(LayerId id, const QString& material) {
  const Layer* l = layer(id);
  const QString m = material.trimmed();
  if (l == nullptr || l->material == m) return;
  Layer after = *l;
  after.material = m;
  undo_.push(new ChangeLayerCommand(this, tr("Layer material"), *l, after));
}

bool Document::removeLayer(LayerId id, LayerContents contents) {
  const Layer* l = layer(id);
  if (id == 0 || l == nullptr) return false;
  std::vector<EntityId> on_layer;
  for (const auto& [eid, e] : entities_) {
    if (e.layer == id) on_layer.push_back(eid);
  }
  const auto index = static_cast<int>(l - layers_.data());
  const Layer copy = *l;
  const bool current = current_layer_ == id;
  // one undo step: first the objects (moved or deleted), then the layer itself
  undo_.beginMacro(tr("Delete layer %1").arg(l->name));
  if (!on_layer.empty()) {
    if (contents == LayerContents::Delete) {
      undo_.push(new RemoveEntitiesCommand(this, on_layer, tr("Delete objects")));
    } else {
      undo_.push(new AssignLayerCommand(this, on_layer, 0));
    }
  }
  undo_.push(new RemoveLayerCommand(this, copy, index, current));
  undo_.endMacro();
  return true;
}

void Document::setLayerVisible(LayerId id, bool visible) {
  for (Layer& l : layers_) {
    if (l.id == id && l.visible != visible) {
      l.visible = visible;
      markDirty();
      touchLayer(id);
      emit layersChanged();
    }
  }
}

void Document::setLayerLocked(LayerId id, bool locked) {
  for (Layer& l : layers_) {
    if (l.id == id && l.locked != locked) {
      l.locked = locked;
      markDirty();
      touchLayer(id);  // the views and the selection follow (locked objects cannot be picked)
      emit layersChanged();
    }
  }
}

void Document::setCurrentLayer(LayerId id) {
  if (id == current_layer_ || layer(id) == nullptr) return;
  current_layer_ = id;
  markDirty();
  emit layersChanged();
}

void Document::restoreCurrentLayer(LayerId id) {
  if (id == current_layer_ || layer(id) == nullptr) return;
  current_layer_ = id;
  emit layersChanged();
}

LayerId Document::insertLayer(Layer layer, int index) {
  LayerId next = 0;
  for (const Layer& l : layers_) next = std::max(next, l.id + 1);
  if (this->layer(layer.id) != nullptr || layer.id == kCurrentLayer) layer.id = next;
  const LayerId id = layer.id;
  if (index < 0 || index > static_cast<int>(layers_.size())) {
    layers_.push_back(std::move(layer));
  } else {
    layers_.insert(layers_.begin() + index, std::move(layer));
  }
  touchLayer(id);  // objects that were on it (undo of a deletion) take its colour again
  emit layersChanged();
  return id;
}

void Document::eraseLayer(LayerId id) {
  if (std::erase_if(layers_, [id](const Layer& l) { return l.id == id; }) == 0) return;
  if (current_layer_ == id) current_layer_ = 0;
  touchLayer(id);
  emit layersChanged();
}

void Document::changeLayer(LayerId id, const QString& name, const QColor& color, const QString& material) {
  for (Layer& l : layers_) {
    if (l.id != id || (l.name == name && l.color == color && l.material == material)) continue;
    const bool recolour = l.color != color;
    l.name = name;
    l.color = color;
    l.material = material;
    if (recolour) touchLayer(id);
    emit layersChanged();
  }
}

void Document::touchLayer(LayerId id) {
  for (auto& [eid, e] : entities_) {
    if (e.layer == id) {
      ++e.revision;
      emit entityChanged(eid);
    }
  }
}

void Document::clear() { reset({default_layer()}, {}); }

void Document::reset(std::vector<Layer> layers, std::vector<Entity> entities, std::vector<Group> groups,
                     QJsonObject plugin_parameters, QJsonObject workflow, LayerId current_layer) {
  undo_.clear();
  entities_.clear();
  plugin_parameters_ = std::move(plugin_parameters);
  workflow_ = std::move(workflow);
  settings_dirty_ = false;
  groups_ = std::move(groups);
  layers_ = std::move(layers);
  if (layer(0) == nullptr) layers_.insert(layers_.begin(), default_layer());
  current_layer_ = layer(current_layer) != nullptr ? current_layer : 0;
  next_id_ = 1;
  for (Entity& e : entities) {
    if (e.id == 0) e.id = next_id_;
    next_id_ = std::max(next_id_, e.id + 1);
    if (layer(e.layer) == nullptr) e.layer = 0;
    if (group(e.group) == nullptr) e.group = 0;
    entities_.insert_or_assign(e.id, std::move(e));
  }
  file_path_.clear();
  emit layersChanged();
  emit groupsChanged();
  emit documentReset();
}

}  // namespace nfcad::document
