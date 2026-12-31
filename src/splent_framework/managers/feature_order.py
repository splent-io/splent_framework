"""
FeatureLoadOrderResolver: what each feature loads after.

Directly applies the ACTREQ activation principle from:
  "We're Not Gonna Break It! Consistency-Preserving Operators for Efficient
   Product Line Configuration" — Horcas et al., IEEE TSE 2023

The paper observes that activating feature A, when A requires B, mandates
that B must already be active. We apply the same logic to load order:
if the UVL declares 'A => B' (A requires B), then B must be loaded before A.

Algorithm
---------
1. Parse the UVL file to extract:
   - A short-name → package-name mapping from feature attribute blocks
     (e.g.  auth {package 'splent_feature_auth'})
   - 'requires' constraints (A => B)

2. Build a dependency graph over package names:
   for each (A requires B) where both are in the active feature set:
       add directed edge B → A  (B must come before A)
       increment in_degree[A]

3. Run a stable Kahn topological sort:
   - Use a min-heap keyed by original pyproject.toml index so that
     independent features always preserve their declared order.
   - If the sorted result is shorter than the input, a cycle exists →
     raise FeatureError naming the involved features.

4. Return the original pyproject entries reordered by the sorted indices.

What each feature requires counts as well: ``requires``, read from
[tool.splent.contract.requires].features, adds the edge required -> requirer.
So a model says nothing about loading, only which products make sense. Two
features that require each other have no right order between them. The edge
that would close the circle is left out with a warning, and a product that
starts does not stop doing so because of it.

Refinements count too. A refiner always loads after the feature it refines.
The caller passes ``refines`` ({refiner package: base package}), read from
the same metadata the refinement registry uses (each feature's pyproject.toml
in development, the product's splent.contracts.json in a built image). Each
pair whose two features are active adds the edge base -> refiner, with or
without a UVL.

Falls back to the original pyproject.toml order (with a debug log) when no
edge applies to the active feature set.
"""

import heapq
import logging
import os
import re
from collections.abc import Iterable, Mapping
from pathlib import Path

from splent_framework.managers.feature_loader import FeatureEntryParser, FeatureError

logger = logging.getLogger(__name__)


def required_package(entry: str) -> str:
    """The package an entry of ``requires.features`` names: ``auth``,
    ``splent_io/splent_feature_auth`` and ``auth>=1.2`` are the same one."""
    name = re.split(r"[\s<>=!~@;\[]", entry.strip(), maxsplit=1)[0]
    name = name.rsplit("/", 1)[-1]
    if name and not name.startswith("splent_feature_"):
        name = f"splent_feature_{name}"
    return name


def _reaches(graph: Mapping[str, list[str]], start: str, end: str) -> bool:
    """Whether *end* already loads after *start*."""
    seen, stack = {start}, [start]
    while stack:
        pkg = stack.pop()
        if pkg == end:
            return True
        for later in graph[pkg]:
            if later not in seen:
                seen.add(later)
                stack.append(later)
    return False


class FeatureLoadOrderResolver:
    """
    Resolve the correct load order for features declared in pyproject.toml.

    If feature A requires B, in its contract or as 'A => B' in the UVL, B is
    loaded before A, and a refiner is loaded after the feature it refines.  Independent features preserve their original pyproject.toml
    order (stable sort).

    Usage::

        resolver = FeatureLoadOrderResolver()
        ordered = resolver.resolve(
            features_raw, uvl_path, refines=refines, requires=requires
        )
    """

    def __init__(self, parser: FeatureEntryParser | None = None) -> None:
        self._parser = parser or FeatureEntryParser()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def resolve(
        self,
        features_raw: list[str],
        uvl_path: str | None,
        *,
        refines: Mapping[str, str] | None = None,
        requires: Mapping[str, Iterable[str]] | None = None,
    ) -> list[str]:
        """Return *features_raw* with each feature after what it needs.

        Args:
            features_raw: Raw feature entries from pyproject.toml.
            uvl_path:     Absolute path to the product's .uvl file, or None.
            refines:      {refiner package name: base package name}, from each
                          feature's refinement metadata. Optional.
            requires:     {package name: the packages its contract requires}.
                          Optional.

        Returns:
            Reordered list. Independent features keep their original order.

        Raises:
            FeatureError: If a circular dependency is detected.
        """
        if not features_raw:
            return features_raw

        package_map: dict[str, str] = {}
        constraints: list[tuple[str, str]] = []
        if uvl_path and os.path.isfile(uvl_path):
            uvl_text = Path(uvl_path).read_text(encoding="utf-8", errors="replace")
            package_map = self._parse_package_map(uvl_text)
            constraints = self._parse_constraints(uvl_text)
        elif uvl_path:
            logger.debug(
                "UVL not found at %s. It orders no feature.",
                uvl_path,
            )

        if not constraints and not refines and not requires:
            return features_raw

        ordered = self._topological_sort(
            features_raw,
            package_map,
            constraints,
            refines=refines,
            requires=requires,
        )
        if ordered != features_raw:
            reordered = [self._parser.parse(e).name for e in ordered]
            logger.info(
                "Feature load order resolved: %s",
                reordered,
            )
        return ordered

    # ------------------------------------------------------------------
    # UVL parsing
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_package_map(uvl_text: str) -> dict[str, str]:
        """Parse ``{short_name → package_name}`` from UVL feature attribute blocks.

        Handles lines such as::

            auth {org 'splent-io', package 'splent_feature_auth', version 'v1.0.0'}
        """
        mapping: dict[str, str] = {}
        for line in uvl_text.splitlines():
            stripped = line.strip()
            m_name = re.match(r"^(\w+)\s*\{", stripped)
            m_pkg = re.search(r"package\s+['\"]([^'\"]+)['\"]", stripped)
            if m_name and m_pkg:
                mapping[m_name.group(1)] = m_pkg.group(1)
        return mapping

    @staticmethod
    def _parse_constraints(uvl_text: str) -> list[tuple[str, str]]:
        """Parse implication constraints (``A => B``) from UVL text.

        Returns a list of ``(requirer_short_name, required_short_name)`` tuples.
        Only simple binary implications are supported (matching SPLENT's UVL dialect).
        """
        pairs: list[tuple[str, str]] = []
        for line in uvl_text.splitlines():
            line = line.strip().replace("=&gt;", "=>")
            if not line or line.startswith("//"):
                continue
            m = re.match(
                r"^([A-Za-z_][A-Za-z0-9_]*)\s*=>\s*([A-Za-z_][A-Za-z0-9_]*)\s*$",
                line,
            )
            if m:
                pairs.append((m.group(1), m.group(2)))
        return pairs

    def dependencies(
        self,
        features_raw: list[str],
        uvl_path: str | None,
        *,
        refines: Mapping[str, str] | None = None,
        requires: Mapping[str, Iterable[str]] | None = None,
    ) -> dict[str, list[str]]:
        """The entries each entry of *features_raw* must come after.

        The same edges :meth:`resolve` orders by, keyed by raw entry and limited to the active features.
        Two entries with no path between them can start at the same time.
        """
        package_map: dict[str, str] = {}
        constraints: list[tuple[str, str]] = []
        if uvl_path and os.path.isfile(uvl_path):
            uvl_text = Path(uvl_path).read_text(encoding="utf-8", errors="replace")
            package_map = self._parse_package_map(uvl_text)
            constraints = self._parse_constraints(uvl_text)
        entry_of = {self._parser.parse(e).name: e for e in features_raw}
        pkg_to_index = {pkg: i for i, pkg in enumerate(entry_of)}
        graph, _ = self._edges(
            pkg_to_index, package_map, constraints, refines, requires
        )
        result: dict[str, list[str]] = {e: [] for e in features_raw}
        for required, dependents in graph.items():
            for dependent in dependents:
                result[entry_of[dependent]].append(entry_of[required])
        return result

    @staticmethod
    def _edges(
        pkg_to_index: Mapping[str, int],
        package_map: Mapping[str, str],
        constraints: list[tuple[str, str]],
        refines: Mapping[str, str] | None,
        requires: Mapping[str, Iterable[str]] | None = None,
    ) -> tuple[dict[str, list[str]], list[tuple[str, str]]]:
        """``graph[B] = [A, ...]``: A loads after B. Also the refinement pairs.

        Only edges whose two ends are active count.
        """
        graph: dict[str, list[str]] = {pkg: [] for pkg in pkg_to_index}
        for requirer_short, required_short in constraints:
            requirer_pkg = package_map.get(requirer_short)
            required_pkg = package_map.get(required_short)
            if requirer_pkg not in pkg_to_index or required_pkg not in pkg_to_index:
                continue
            graph[required_pkg].append(requirer_pkg)
            logger.debug(
                "Ordering constraint: %s must load before %s",
                required_pkg,
                requirer_pkg,
            )

        # A refiner loads after the feature it refines.
        refinement_edges: list[tuple[str, str]] = []
        for refiner_pkg, base_pkg in (refines or {}).items():
            if refiner_pkg not in pkg_to_index or base_pkg not in pkg_to_index:
                continue
            if refiner_pkg == base_pkg:
                continue
            graph[base_pkg].append(refiner_pkg)
            refinement_edges.append((refiner_pkg, base_pkg))
            logger.debug(
                "%s must load before %s, which refines it",
                base_pkg,
                refiner_pkg,
            )

        for pkg in pkg_to_index:
            for required in (requires or {}).get(pkg, ()):
                if required == pkg or required not in pkg_to_index:
                    continue
                if pkg in graph[required]:
                    continue
                if _reaches(graph, pkg, required):
                    logger.warning(
                        "%s requires %s, which already loads after it. Remove "
                        "one of the two requirements.",
                        pkg,
                        required,
                    )
                    continue
                graph[required].append(pkg)
        return graph, refinement_edges

    # ------------------------------------------------------------------
    # Topological sort — Kahn's algorithm (stable)
    # ------------------------------------------------------------------

    def _topological_sort(
        self,
        features_raw: list[str],
        package_map: dict[str, str],  # {short_name → package_name}
        constraints: list[tuple[str, str]],  # [(requirer_short, required_short)]
        *,
        refines: Mapping[str, str] | None = None,  # {refiner_pkg → base_pkg}
        requires: Mapping[str, Iterable[str]] | None = None,
    ) -> list[str]:
        """Stable Kahn topological sort over *features_raw*.

        Features with no mutual dependency preserve their original order.
        Raises FeatureError if a circular dependency is detected.
        """
        # Resolve each entry to its package name via FeatureEntryParser.
        # Pair: (original_index, raw_entry, package_name)
        parsed: list[tuple[int, str, str]] = [
            (i, entry, self._parser.parse(entry).name)
            for i, entry in enumerate(features_raw)
        ]
        # The graph is keyed by package name, so one feature declared twice
        # (two spellings, or two versions) would collapse into one node and
        # surface below as a cycle with no members. Report it as what it is.
        entries_by_pkg: dict[str, list[str]] = {}
        for _, entry, pkg in parsed:
            entries_by_pkg.setdefault(pkg, []).append(entry)
        duplicates = {p: e for p, e in entries_by_pkg.items() if len(e) > 1}
        if duplicates:
            details = "; ".join(
                f"{pkg} is declared more than once: {entries}"
                for pkg, entries in duplicates.items()
            )
            raise FeatureError(
                f"Duplicate features in the product: {details}. "
                "Keep one entry per feature in pyproject.toml."
            )

        pkg_to_index: dict[str, int] = {pkg: i for i, _, pkg in parsed}

        # Build reverse lookup: package_name → UVL short name (for error messages)
        pkg_to_short: dict[str, str] = {v: k for k, v in package_map.items()}

        graph, refinement_edges = self._edges(
            pkg_to_index, package_map, constraints, refines, requires
        )
        in_degree: dict[str, int] = {pkg: 0 for pkg in pkg_to_index}
        for dependents in graph.values():
            for dependent in dependents:
                in_degree[dependent] += 1
        active_constraints = sum(len(d) for d in graph.values())

        if active_constraints == 0:
            return features_raw  # No applicable constraints — keep original order.

        # Min-heap keyed by original pyproject index → stable ordering.
        heap: list[tuple[int, str]] = [
            (pkg_to_index[pkg], pkg) for pkg, deg in in_degree.items() if deg == 0
        ]
        heapq.heapify(heap)

        sorted_indices: list[int] = []

        while heap:
            _, pkg = heapq.heappop(heap)
            sorted_indices.append(pkg_to_index[pkg])
            for dependent in graph[pkg]:
                in_degree[dependent] -= 1
                if in_degree[dependent] == 0:
                    heapq.heappush(heap, (pkg_to_index[dependent], dependent))

        if len(sorted_indices) != len(features_raw):
            # Not all nodes were processed → cycle exists.
            cycle_pkgs = [pkg for pkg, deg in in_degree.items() if deg > 0]
            cycle_names = [pkg_to_short.get(p, p) for p in cycle_pkgs]
            message = (
                f"Circular dependency detected among features: {cycle_names}. "
                f"Review the 'constraints' section in your .uvl file."
            )
            involved = [
                f"{refiner} refines {base}"
                for refiner, base in refinement_edges
                if refiner in cycle_pkgs and base in cycle_pkgs
            ]
            if involved:
                message += (
                    " Each refiner loads after the feature it refines, so these "
                    f"refinements take part too ({', '.join(involved)})."
                )
            raise FeatureError(message)

        return [features_raw[i] for i in sorted_indices]
