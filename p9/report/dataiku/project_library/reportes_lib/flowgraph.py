# -*- coding: utf-8 -*-
"""Deteccion del dataset terminal de un reporte en el Flow de Dataiku."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Set

from . import config


class TerminalAmbiguousError(ValueError):
    def __init__(self, candidates: Iterable[str], base_dataset: str) -> None:
        self.candidates = sorted(str(item) for item in candidates)
        self.base_dataset = base_dataset
        super().__init__(
            "Se detectaron varios datasets finales para {}: {}. "
            "Elige uno y guarda la seleccion.".format(
                base_dataset, ", ".join(self.candidates)
            )
        )


def _project(project=None):
    if project is not None:
        return project
    import dataiku  # type: ignore

    return dataiku.api_client().get_default_project()


def _graph_nodes(graph) -> Optional[Dict[str, Any]]:
    nodes = getattr(graph, "nodes", None)
    return nodes if isinstance(nodes, dict) else None


def _edges_from_graph(nodes: Dict[str, Any]) -> Dict[str, Set[str]]:
    adjacency: Dict[str, Set[str]] = {}
    for node in nodes.values():
        if not isinstance(node, dict) or node.get("type") != "COMPUTABLE_DATASET":
            continue
        ref = node.get("ref")
        if not ref:
            continue
        downstream: Set[str] = set()
        for recipe_key in node.get("successors") or []:
            recipe = nodes.get(recipe_key)
            if not isinstance(recipe, dict):
                continue
            for child_key in recipe.get("successors") or []:
                child = nodes.get(child_key)
                if not isinstance(child, dict):
                    continue
                if child.get("type") == "COMPUTABLE_DATASET":
                    child_ref = child.get("ref")
                    if child_ref:
                        downstream.add(str(child_ref))
        adjacency[str(ref)] = downstream
    return adjacency


def _recipe_refs(payload: Any) -> Set[str]:
    refs: Set[str] = set()
    if not isinstance(payload, dict):
        return refs
    for role in payload.values():
        if not isinstance(role, dict):
            continue
        for item in role.get("items") or []:
            ref = item.get("ref")
            if ref:
                refs.add(str(ref).split(".")[-1])
    return refs


def _edges_from_recipes(project) -> Dict[str, Set[str]]:
    adjacency: Dict[str, Set[str]] = {}
    try:
        recipes = project.list_recipes()
    except Exception:
        return adjacency
    for item in recipes:
        name = item.get("name") or item.get("ref")
        if not name:
            continue
        try:
            settings = project.get_recipe(name).get_settings()
            inputs = _recipe_refs(settings.get_recipe_inputs())
            outputs = _recipe_refs(settings.get_recipe_outputs())
        except Exception:
            continue
        for source in inputs:
            adjacency.setdefault(source, set()).update(outputs)
        for output in outputs:
            adjacency.setdefault(output, set())
    return adjacency


def _adjacency(project, base_dataset: str) -> Dict[str, Set[str]]:
    try:
        graph = project.get_flow().get_graph()
        nodes = _graph_nodes(graph)
        if nodes:
            adjacency = _edges_from_graph(nodes)
            if base_dataset in adjacency:
                return adjacency
    except Exception:
        pass
    return _edges_from_recipes(project)


def _reachable(adjacency: Dict[str, Set[str]], start: str) -> Set[str]:
    seen: Set[str] = set()
    stack = list(adjacency.get(start) or [])
    while stack:
        node = stack.pop()
        if node in seen:
            continue
        seen.add(node)
        stack.extend(adjacency.get(node) or [])
    return seen


def _candidates(adjacency: Dict[str, Set[str]], base_dataset: str) -> List[str]:
    reachable = _reachable(adjacency, base_dataset)
    return sorted(node for node in reachable if not adjacency.get(node))


def _build_timestamp(info) -> float:
    try:
        value = getattr(info, "last_build_end_time", None)
    except Exception:
        value = None
    if value is None:
        try:
            raw = info.get_raw()
            value = (raw.get("lastBuild") or {}).get("buildEndTime")
        except Exception:
            value = None
    if isinstance(value, datetime):
        try:
            return value.timestamp()
        except Exception:
            return 0.0
    if isinstance(value, (int, float)):
        numeric = float(value)
        return numeric / 1000.0 if numeric > 100000000000 else numeric
    return 0.0


def _tags(info) -> Set[str]:
    try:
        raw = info.get_raw()
    except Exception:
        return set()
    tags = raw.get("tags") or []
    if not tags:
        tags = (raw.get("metadata") or {}).get("tags") or []
    return {str(tag).lower() for tag in tags}


def _dataset_info(project, name: str) -> Dict[str, Any]:
    record: Dict[str, Any] = {
        "name": name,
        "build_ts": 0.0,
        "success": None,
        "tags": set(),
    }
    try:
        info = project.get_dataset(name).get_info()
        record["build_ts"] = _build_timestamp(info)
        try:
            record["success"] = getattr(info, "is_last_build_successful", None)
        except Exception:
            record["success"] = None
        record["tags"] = _tags(info)
    except Exception:
        pass
    return record


def _is_marked(record: Dict[str, Any]) -> bool:
    name = str(record.get("name") or "").lower()
    if any(name.endswith(suffix) for suffix in config.TERMINAL_SUFFIXES):
        return True
    return config.TERMINAL_TAG.lower() in record.get("tags", set())


def _select(candidates: List[Dict[str, Any]]):
    if len(candidates) == 1:
        return candidates[0], "auto"
    marked = [item for item in candidates if _is_marked(item)]
    pool = marked or candidates
    successful = [item for item in pool if item.get("success") is not False]
    if successful:
        pool = successful
    built = [item for item in pool if float(item.get("build_ts") or 0) > 0]
    if built:
        latest = max(float(item.get("build_ts") or 0) for item in built)
        newest = [
            item for item in built if float(item.get("build_ts") or 0) == latest
        ]
        if len(newest) == 1:
            return newest[0], "auto"
        pool = newest
    if len(pool) == 1:
        return pool[0], "auto"
    return None, "ambiguous"


def resolve_terminal(
    base_dataset: str, override: Optional[str] = None, project=None
) -> Dict[str, Any]:
    project = _project(project)
    base = str(base_dataset or "").strip()
    if not base:
        raise ValueError("No se indico el dataset base del reporte.")

    override = str(override or "").strip()
    if override:
        try:
            dataset = project.get_dataset(override)
            get_info = getattr(dataset, "get_info", None)
            if callable(get_info):
                get_info()
        except Exception as exc:
            raise ValueError(
                "El dataset terminal configurado no existe: {}".format(override)
            ) from exc
        return {
            "dataset_terminal": override,
            "dataset_candidates": [override],
            "resolution": "override",
        }

    adjacency = _adjacency(project, base)
    candidates = _candidates(adjacency, base)
    if not candidates:
        return {
            "dataset_terminal": base,
            "dataset_candidates": [base],
            "resolution": "fallback",
        }

    infos = [_dataset_info(project, name) for name in candidates]
    chosen, resolution = _select(infos)
    names = sorted(item["name"] for item in infos)
    if chosen is None:
        raise TerminalAmbiguousError(names, base)
    return {
        "dataset_terminal": chosen["name"],
        "dataset_candidates": names,
        "resolution": resolution,
    }
