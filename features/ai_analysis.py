"""Evidence-based AI analysis for selected architecture snapshots."""

import streamlit as st

from architecture_model.ai_analyzer import analyze_architecture
from database.repository import get_snapshots, get_components, get_relationships
from features.architecture_history import get_repositories


def _value(row, key, default=None):
    try:
        value = row[key]
        return default if value is None else value
    except (KeyError, IndexError, TypeError):
        return default


def _snapshot_label(snapshot):
    snapshot_id = _value(snapshot, "id", "N/A")
    commit_hash = str(_value(snapshot, "commit_hash", "unknown"))
    version = _value(snapshot, "version")
    prefix = f"{version} | " if version else ""
    return f"Snapshot {snapshot_id} | {prefix}Commit: {commit_hash[:12]}"


def _normalize_repository_url(value):
    """Normalize GitHub URLs consistently for database/session matching."""
    if not value:
        return ""
    value = str(value).strip().rstrip("/")
    if value.lower().endswith(".git"):
        value = value[:-4]
    return value.lower()


def _resolve_repository_ids():
    """Resolve all database rows representing the active GitHub repository.

    The older sidebar persistence path created a new repositories row for
    every recovered commit. Include snapshots from all matching rows so those
    already-saved commits remain comparable.
    """
    repositories = get_repositories()
    selected_url = (
        st.session_state.get("evolution_repo_url")
        or st.session_state.get("repository_url")
        or st.session_state.get("selected_repo_url")
    )
    normalized_url = _normalize_repository_url(selected_url)

    if normalized_url:
        matching_ids = [
            int(repository["id"])
            for repository in repositories
            if _normalize_repository_url(repository.get("url")) == normalized_url
        ]
        if matching_ids:
            return set(matching_ids)

    batch_results = st.session_state.get("github_evolution_results") or []
    batch_ids = {
        int(item["repository_id"])
        for item in batch_results
        if isinstance(item, dict) and item.get("repository_id") is not None
    }
    if batch_ids:
        return batch_ids

    for key in ("evolution_repository_id", "architecture_history_repository"):
        value = st.session_state.get(key)
        if value is not None:
            try:
                repository_id = int(value)
                if any(int(row["id"]) == repository_id for row in repositories):
                    return {repository_id}
            except (TypeError, ValueError, KeyError):
                pass

    return set()


def _load_snapshot_evidence(snapshot):
    """Load the normalized component and relationship rows for one snapshot ID."""
    snapshot_id = int(_value(snapshot, "id"))
    components = []
    for row in get_components(snapshot_id):
        components.append({
            # The database row ID is different for every snapshot. Use the
            # stable architecture component key, then its name as a fallback.
            "id": _value(row, "component_key") or _value(row, "name"),
            "name": _value(row, "name") or _value(row, "component_key") or "Unnamed component",
            "type": _value(row, "component_type"),
            "layer": _value(row, "layer"),
            "responsibility": _value(row, "responsibility"),
        })

    relationships = []
    for row in get_relationships(snapshot_id):
        source = _value(row, "source")
        target = _value(row, "target")
        relation_type = _value(row, "relationship_type")
        if source is not None and target is not None:
            relationships.append({
                "source": str(source),
                "target": str(target),
                "type": str(relation_type or "depends on"),
            })

    return components, relationships


def _compare_evidence(old_components, new_components, old_relationships, new_relationships):
    def component_key(item):
        return str(item.get("id") or item.get("name"))

    old_component_map = {component_key(item): item for item in old_components}
    new_component_map = {component_key(item): item for item in new_components}
    old_relation_set = {
        (item["source"], item["target"], item["type"]) for item in old_relationships
    }
    new_relation_set = {
        (item["source"], item["target"], item["type"]) for item in new_relationships
    }

    added_components = [new_component_map[key] for key in sorted(new_component_map.keys() - old_component_map.keys())]
    removed_components = [old_component_map[key] for key in sorted(old_component_map.keys() - new_component_map.keys())]
    common_keys = old_component_map.keys() & new_component_map.keys()
    modified_components = []
    for key in sorted(common_keys):
        before, after = old_component_map[key], new_component_map[key]
        changed_fields = [
            field for field in ("name", "type", "layer", "responsibility")
            if before.get(field) != after.get(field)
        ]
        if changed_fields:
            modified_components.append({
                "component": after.get("name"),
                "changed_fields": changed_fields,
                "before": before,
                "after": after,
            })

    added_relationships = sorted(new_relation_set - old_relation_set)
    removed_relationships = sorted(old_relation_set - new_relation_set)

    return {
        "components_added": added_components,
        "components_removed": removed_components,
        "components_modified": modified_components,
        "components_unchanged": len(common_keys) - len(modified_components),
        "relationships_added": [
            {"source": s, "target": t, "type": kind}
            for s, t, kind in added_relationships
        ],
        "relationships_removed": [
            {"source": s, "target": t, "type": kind}
            for s, t, kind in removed_relationships
        ],
        "relationships_unchanged": len(old_relation_set & new_relation_set),
    }


def _build_ai_input(old_snapshot, new_snapshot, old_components, new_components,
                    old_relationships, new_relationships, comparison):
    old_id = _value(old_snapshot, "id")
    new_id = _value(new_snapshot, "id")
    return {
        "snapshot": {
            "older": {
                "id": old_id,
                "version": _value(old_snapshot, "version"),
                "commit_hash": _value(old_snapshot, "commit_hash"),
                "timestamp": _value(old_snapshot, "timestamp"),
            },
            "newer": {
                "id": new_id,
                "version": _value(new_snapshot, "version"),
                "commit_hash": _value(new_snapshot, "commit_hash"),
                "timestamp": _value(new_snapshot, "timestamp"),
            },
        },
        "components": {
            "older": old_components,
            "newer": new_components,
        },
        "relationships": {
            "older": old_relationships,
            "newer": new_relationships,
        },
        "changes": comparison,
    }


def render_ai_analysis():
    st.title("🤖 AI Architecture Analysis")
    st.markdown("Use AI to analyze the architectural evolution between two architecture snapshots.")

    batch_results = st.session_state.get("github_evolution_results") or []
    batch_url = st.session_state.get("github_evolution_results_url")
    active_url = (
        st.session_state.get("evolution_repo_url")
        or st.session_state.get("repository_url")
        or st.session_state.get("selected_repo_url")
    )

    # Prefer the commit hashes supplied by the combined sidebar. Snapshot IDs
    # can be stale after earlier runs, and a repository can have legacy rows
    # under more than one database repository_id.
    batch_hashes = []
    if (
        batch_results and batch_url and active_url
        and _normalize_repository_url(batch_url) == _normalize_repository_url(active_url)
    ):
        batch_hashes = list(dict.fromkeys(
            str(item.get("commit_hash", "")).strip().lower()
            for item in batch_results
            if isinstance(item, dict) and item.get("commit_hash")
        ))

    all_snapshots = list(get_snapshots() or [])
    snapshots = []
    if batch_hashes:
        wanted_hashes = set(batch_hashes)
        snapshots = [
            row for row in all_snapshots
            if str(_value(row, "commit_hash", "") or "").strip().lower() in wanted_hashes
        ]

        # If a sidebar result has no persisted snapshot row, rebuild only
        # that missing commit using the already-cloned repository.
        found_hashes = {
            str(_value(row, "commit_hash", "") or "").strip().lower()
            for row in snapshots
        }
        missing_hashes = [value for value in batch_hashes if value not in found_hashes]
        repository_path = (
            st.session_state.get("evolution_repo_path")
            or st.session_state.get("github_repo_path")
            or st.session_state.get("repository_local_path")
        )
        if missing_hashes and repository_path:
            try:
                from architecture_model.github_evolution_pipeline import analyze_commit
                for commit_hash in missing_hashes:
                    analyze_commit(
                        repository_path=str(repository_path),
                        repository_url=str(active_url),
                        commit_hash=commit_hash,
                    )
                all_snapshots = list(get_snapshots() or [])
                snapshots = [
                    row for row in all_snapshots
                    if str(_value(row, "commit_hash", "") or "").strip().lower() in wanted_hashes
                ]
            except Exception as error:
                st.warning(f"Some Evolution snapshots could not be refreshed for AI comparison: {error}")

    if not snapshots:
        repository_ids = _resolve_repository_ids()
        snapshots = [
            row for row in all_snapshots
            if int(_value(row, "repository_id", -1)) in repository_ids
        ] if repository_ids else []

    repository_ids = {
        int(_value(row, "repository_id", -1))
        for row in snapshots
        if _value(row, "repository_id") is not None
    }
    repository_id = min(repository_ids) if repository_ids else None
    if not snapshots:
        st.info("Load a repository and generate its architecture snapshots using the GitHub Repository Input in the sidebar.")
        return

    # A Git commit is one repository version. Previous runs could insert
    # multiple database snapshots for the same commit; keep only the newest
    # database record for each distinct commit so users cannot compare a
    # commit against itself under two different snapshot IDs.
    snapshots_by_commit = {}
    for snapshot in snapshots:
        commit_hash = str(_value(snapshot, "commit_hash", "") or "").strip().lower()
        identity = commit_hash or f"snapshot-{_value(snapshot, 'id', '')}"
        current = snapshots_by_commit.get(identity)
        current_rank = (
            str(_value(snapshot, "timestamp", "") or ""),
            int(_value(snapshot, "id", 0)),
        )
        previous_rank = (
            str(_value(current, "timestamp", "") or ""),
            int(_value(current, "id", 0)),
        ) if current is not None else None
        if current is None or current_rank > previous_rank:
            snapshots_by_commit[identity] = snapshot
    snapshots = list(snapshots_by_commit.values())

    # The database query returns newest first. Display oldest first so the
    # Older/Newer selectors and their defaults have chronological meaning.
    snapshots.sort(key=lambda row: (_value(row, "timestamp", "") or "", int(_value(row, "id", 0))))

    st.caption(f"{len(snapshots)} distinct Git commits available for comparison.")
    if len(snapshots) < 2:
        st.warning(
            "At least two different Git commits with saved architecture snapshots are required. "
            "Duplicate snapshots of the same commit are intentionally excluded. "
            "Generate snapshots for multiple commits from GitHub Commit Evolution."
        )
        return

    # Reset previous selections when the repository or sidebar commit changes.
    sidebar_commit = (
        st.session_state.get("evolution_selected_commit")
        or st.session_state.get("selected_commit")
    )
    selection_context = (
        repository_id,
        str(sidebar_commit or ""),
        tuple(str(_value(item, "commit_hash", "")) for item in snapshots),
    )
    if st.session_state.get("ai_analysis_context") != selection_context:
        st.session_state.pop("ai_old_snapshot", None)
        st.session_state.pop("ai_new_snapshot", None)
        st.session_state["ai_analysis_context"] = selection_context

    labels = [_snapshot_label(snapshot) for snapshot in snapshots]
    lookup = {label: snapshot for label, snapshot in zip(labels, snapshots)}

    # If the sidebar commit already has a saved snapshot, use it as the
    # default newer version. Otherwise default to the latest saved snapshot.
    newer_default_index = len(snapshots) - 1
    if sidebar_commit:
        for index, snapshot in enumerate(snapshots):
            saved_commit = str(_value(snapshot, "commit_hash", ""))
            if saved_commit.lower().startswith(str(sidebar_commit).lower()):
                newer_default_index = index
                break
    # If the selected sidebar commit is the oldest available one, choose the
    # next distinct commit as the newer side so defaults never compare a
    # snapshot with itself.
    if newer_default_index == 0 and len(snapshots) > 1:
        newer_default_index = 1
    older_default_index = max(0, newer_default_index - 1)

    col1, col2 = st.columns(2)
    with col1:
        old_label = st.selectbox(
            "Older snapshot", labels, index=older_default_index, key="ai_old_snapshot"
        )
    with col2:
        new_label = st.selectbox(
            "Newer snapshot", labels, index=newer_default_index, key="ai_new_snapshot"
        )

    old_snapshot = lookup[old_label]
    new_snapshot = lookup[new_label]
    old_id = int(_value(old_snapshot, "id"))
    new_id = int(_value(new_snapshot, "id"))

    if old_id == new_id:
        st.warning("Choose two different snapshots.")
        return

    old_components, old_relationships = _load_snapshot_evidence(old_snapshot)
    new_components, new_relationships = _load_snapshot_evidence(new_snapshot)
    comparison = _compare_evidence(
        old_components, new_components, old_relationships, new_relationships
    )

    st.caption(f"Repository ID: {repository_id} · Comparing snapshot {old_id} → snapshot {new_id}")
    metric_cols = st.columns(4)
    metric_cols[0].metric("Components added", len(comparison["components_added"]))
    metric_cols[1].metric("Components removed", len(comparison["components_removed"]))
    metric_cols[2].metric("Relationships added", len(comparison["relationships_added"]))
    metric_cols[3].metric("Relationships removed", len(comparison["relationships_removed"]))

    with st.expander("Review the exact evidence sent for analysis", expanded=False):
        st.write("**Added components**", comparison["components_added"] or "None")
        st.write("**Removed components**", comparison["components_removed"] or "None")
        st.write("**Modified components**", comparison["components_modified"] or "None")
        st.write("**Added relationships**", comparison["relationships_added"] or "None")
        st.write("**Removed relationships**", comparison["relationships_removed"] or "None")
        st.caption(
            f"Older snapshot: {len(old_components)} components, {len(old_relationships)} relationships · "
            f"Newer snapshot: {len(new_components)} components, {len(new_relationships)} relationships"
        )

    old_snapshot_empty = not old_components and not old_relationships
    new_snapshot_empty = not new_components and not new_relationships
    if old_snapshot_empty or new_snapshot_empty:
        st.warning("At least one selected snapshot contains no saved architecture evidence. This may be an older/empty snapshot created by a previous extraction run.")
        repository_path = st.session_state.get("evolution_repo_path")
        repository_url = st.session_state.get("evolution_repo_url") or st.session_state.get("repository_url")
        if repository_path and repository_url and st.button("Rebuild these snapshots from the selected Git commits", key="ai_rebuild_empty_snapshots"):
            try:
                from architecture_model.github_evolution_pipeline import analyze_commit
                rebuilt = []
                with st.spinner("Re-parsing both selected Git commits and saving complete architecture snapshots..."):
                    for selected_snapshot in (old_snapshot, new_snapshot):
                        commit_hash = _value(selected_snapshot, "commit_hash")
                        if not commit_hash:
                            raise ValueError("A selected snapshot is missing its Git commit hash.")
                        rebuilt.append(analyze_commit(
                            repository_path=str(repository_path),
                            repository_url=str(repository_url),
                            commit_hash=str(commit_hash),
                        ))
                # Replace only the rebuilt commits inside the requested batch.
                # Keep the remaining selected commit history (for example, all 15).
                previous_batch = st.session_state.get("github_evolution_results") or []
                rebuilt_by_commit = {
                    str(item["commit_hash"]).lower(): item
                    for item in rebuilt
                }
                updated_batch = []
                replaced = set()
                for item in previous_batch:
                    key = str(item.get("commit_hash", "")).lower()
                    if key in rebuilt_by_commit:
                        updated_batch.append(rebuilt_by_commit[key])
                        replaced.add(key)
                    else:
                        updated_batch.append(item)
                for key, item in rebuilt_by_commit.items():
                    if key not in replaced:
                        updated_batch.append(item)
                st.session_state["github_evolution_results"] = updated_batch
                st.session_state["github_evolution_results_url"] = repository_url
                st.session_state["ai_analysis_context"] = None
                st.success("Both commits were re-parsed. The snapshot list will refresh with the new architecture evidence.")
                st.rerun()
            except Exception as error:
                st.error(f"Snapshot rebuild failed: {error}")
        else:
            st.info("Use the rebuild button to extract the selected commits again. AI will not invent architecture details when the database is empty.")
        return

    if st.button("🔍 Show Improvements", key="ai_show_improvements"):
        st.subheader("Architecture Improvements")
        st.write(f"Comparing snapshot **{old_id}** → **{new_id}**")
        if comparison["components_added"]:
            st.markdown("**Components added**")
            for item in comparison["components_added"]:
                st.success(item["name"])
        if comparison["components_removed"]:
            st.markdown("**Components removed**")
            for item in comparison["components_removed"]:
                st.warning(item["name"])
        if comparison["components_modified"]:
            st.markdown("**Components modified**")
            for item in comparison["components_modified"]:
                st.info(f'{item["component"]}: {", ".join(item["changed_fields"])}')
        if comparison["relationships_added"]:
            st.markdown("**Relationships added**")
            for item in comparison["relationships_added"]:
                st.success(f'{item["source"]} → {item["target"]} ({item["type"]})')
        if comparison["relationships_removed"]:
            st.markdown("**Relationships removed**")
            for item in comparison["relationships_removed"]:
                st.warning(f'{item["source"]} → {item["target"]} ({item["type"]})')
        total = (
            len(comparison["components_added"]) + len(comparison["components_removed"])
            + len(comparison["components_modified"])
            + len(comparison["relationships_added"]) + len(comparison["relationships_removed"])
        )
        st.info(f"{total} structural change(s) detected." if total else "No structural changes detected.")

    if st.button("🤖 Analyze Architecture", key="run_ai_analysis"):
        architecture_data = _build_ai_input(
            old_snapshot, new_snapshot, old_components, new_components,
            old_relationships, new_relationships, comparison
        )
        with st.spinner("Analyzing the selected snapshot comparison..."):
            try:
                result = analyze_architecture(architecture_data)
                if not result or not str(result).strip():
                    st.warning("Groq returned an empty analysis. Please try again.")
                else:
                    st.subheader("AI Architecture Analysis")
                    st.markdown(result)
            except Exception as error:
                st.error(f"AI analysis failed: {error}")
