import os
from dataclasses import dataclass, field
from typing import List, Dict, Set, Optional, Tuple

from .git_adapter import ChangedFile, ChangedRegion
from .symbol_parser import SymbolParser, CodeSymbol, FileAnalysisResult
from .graph_engine import GraphTraversalEngine
from .symbol_diff import DeletedSymbol, RenamedSymbol


@dataclass
class DependencyEdge:
    from_file: str
    to_file: str
    via_symbols: List[str] = field(default_factory=list)
    edge_type: str = 'import'


@dataclass
class ImpactResult:
    changed_symbols: List[CodeSymbol] = field(default_factory=list)
    impacted_files: Set[str] = field(default_factory=set)
    impacted_symbols: List[Tuple[str, str]] = field(default_factory=list)
    impacted_interfaces: List[str] = field(default_factory=list)
    dependency_chains: Dict[str, List[str]] = field(default_factory=dict)
    deleted_symbols: List[DeletedSymbol] = field(default_factory=list)
    renamed_symbols: List[RenamedSymbol] = field(default_factory=list)

    def add_chain(self, target_file: str, chain: List[str]):
        if target_file not in self.dependency_chains or len(chain) < len(self.dependency_chains[target_file]):
            self.dependency_chains[target_file] = chain


def find_symbols_in_regions(analysis: FileAnalysisResult, regions: List[ChangedRegion]) -> List[CodeSymbol]:
    result: List[CodeSymbol] = []
    for s in analysis.symbols:
        for region in regions:
            if region.start_line <= s.end_line and region.end_line >= s.start_line:
                result.append(s)
                break
    return result


class DependencyGraph:

    def __init__(self, project_root: str = '.', parser: Optional[SymbolParser] = None):
        self.project_root = os.path.abspath(project_root)
        self.parser = parser or SymbolParser(self.project_root)
        self.engine = GraphTraversalEngine()
        self._built = False

    def build(self, scan_dirs: Optional[List[str]] = None):
        if self._built:
            return

        scan_dirs = scan_dirs or [self.project_root]
        all_files = self._collect_source_files(scan_dirs)

        for file_path in all_files:
            self._analyze_and_register(file_path)

        self._built = True

    def _collect_source_files(self, scan_dirs: List[str]) -> List[str]:
        files: List[str] = []
        allowed_extensions = {'.py', '.js', '.ts', '.jsx', '.tsx'}
        excluded_dirs = {
            'node_modules', '.git', '__pycache__', '.venv', 'venv',
            'dist', 'build', '.next', '.nuxt', 'coverage',
        }

        for scan_dir in scan_dirs:
            for root, dirs, filenames in os.walk(scan_dir):
                dirs[:] = [d for d in dirs if d not in excluded_dirs]
                for filename in filenames:
                    ext = os.path.splitext(filename)[1].lower()
                    if ext in allowed_extensions:
                        files.append(os.path.join(root, filename))

        return files

    def _analyze_and_register(self, file_path: str):
        abs_path = os.path.abspath(file_path)
        analysis = self.parser.parse_file(abs_path)
        if analysis is None:
            return

        self.engine.add_node(abs_path)

        for sym in analysis.symbols:
            self.engine.register_symbol(abs_path, sym.full_name)
            self.engine.register_symbol(abs_path, sym.name)

        for imp in analysis.imports:
            resolved = self.parser.resolve_module_path(imp.source_module, abs_path)
            if resolved:
                resolved_abs = os.path.abspath(resolved)
                self.engine.add_edge(
                    abs_path, resolved_abs,
                    edge_type='import',
                    metadata={'via_symbols': imp.imported_names},
                )

    def analyze_impact(
        self,
        changed_files: List,
        changed_symbols: List[CodeSymbol],
        deleted_symbols: Optional[List[DeletedSymbol]] = None,
        renamed_symbols: Optional[List[RenamedSymbol]] = None,
    ) -> ImpactResult:
        self.build()

        deleted_symbols = deleted_symbols or []
        renamed_symbols = renamed_symbols or []

        result = ImpactResult(
            changed_symbols=changed_symbols,
            deleted_symbols=deleted_symbols,
            renamed_symbols=renamed_symbols,
        )

        changed_file_paths = set()
        for cf in changed_files:
            abs_path = cf.abs_path or os.path.join(self.project_root, cf.file_path)
            abs_path = os.path.abspath(abs_path)
            if os.path.exists(abs_path):
                changed_file_paths.add(abs_path)

        for ds in deleted_symbols:
            abs_path = os.path.abspath(ds.file_path)
            if os.path.exists(abs_path):
                changed_file_paths.add(abs_path)
            elif ds.file_path in {cf.file_path for cf in changed_files}:
                for cf in changed_files:
                    if cf.file_path == ds.file_path:
                        changed_file_paths.add(cf.abs_path or abs_path)

        for rs in renamed_symbols:
            abs_path = os.path.abspath(rs.file_path)
            if os.path.exists(abs_path):
                changed_file_paths.add(abs_path)

        result.impacted_files = set(changed_file_paths)

        for file_path in changed_file_paths:
            reachable, chains = self.engine.bfs_reverse(file_path)
            result.impacted_files.update(reachable)
            for target, chain in chains.items():
                result.add_chain(target, chain)

        for symbol in changed_symbols:
            self._collect_symbol_impact(symbol, result)

        for ds in deleted_symbols:
            self._collect_deleted_symbol_impact(ds, result)

        for rs in renamed_symbols:
            self._collect_renamed_symbol_impact(rs, result)

        self._detect_interfaces(changed_files, changed_symbols, result)

        return result

    def _collect_symbol_impact(self, symbol: CodeSymbol, result: ImpactResult):
        names_to_check = [symbol.full_name, symbol.name]
        for name in names_to_check:
            defining_files = self.engine.get_nodes_for_symbol(name)
            for def_file in defining_files:
                reverse_deps = self.engine.get_reverse_deps(def_file)
                for dep_file in reverse_deps:
                    result.impacted_files.add(dep_file)
                    analysis = self.parser.parse_file(dep_file)
                    if analysis and name in analysis.referenced_names:
                        result.impacted_symbols.append((name, dep_file))

    def _collect_deleted_symbol_impact(self, ds: DeletedSymbol, result: ImpactResult):
        old_names = [ds.symbol.full_name, ds.symbol.name]
        for name in old_names:
            defining_files = self.engine.get_nodes_for_symbol(name)
            for def_file in defining_files:
                reverse_deps = self.engine.get_reverse_deps(def_file)
                for dep_file in reverse_deps:
                    result.impacted_files.add(dep_file)
                    analysis = self.parser.parse_file(dep_file)
                    if analysis and name in analysis.referenced_names:
                        result.impacted_symbols.append(
                            (f"{name} [DELETED]", dep_file)
                        )

        for node_id in self.engine.get_all_nodes():
            analysis = self.parser.parse_file(node_id)
            if analysis is None:
                continue
            for name in old_names:
                if name in analysis.referenced_names:
                    result.impacted_files.add(node_id)
                    result.impacted_symbols.append(
                        (f"{name} [DELETED]", node_id)
                    )

    def _collect_renamed_symbol_impact(self, rs: RenamedSymbol, result: ImpactResult):
        old_names = [rs.old_symbol.full_name, rs.old_symbol.name]
        for name in old_names:
            defining_files = self.engine.get_nodes_for_symbol(name)
            for def_file in defining_files:
                reverse_deps = self.engine.get_reverse_deps(def_file)
                for dep_file in reverse_deps:
                    result.impacted_files.add(dep_file)
                    analysis = self.parser.parse_file(dep_file)
                    if analysis and name in analysis.referenced_names:
                        result.impacted_symbols.append(
                            (f"{name} -> {rs.new_symbol.name} [RENAMED]", dep_file)
                        )

        for node_id in self.engine.get_all_nodes():
            analysis = self.parser.parse_file(node_id)
            if analysis is None:
                continue
            for name in old_names:
                if name in analysis.referenced_names:
                    result.impacted_files.add(node_id)
                    result.impacted_symbols.append(
                        (f"{name} -> {rs.new_symbol.name} [RENAMED]", node_id)
                    )

    def _detect_interfaces(self, changed_files, changed_symbols: List[CodeSymbol], result: ImpactResult):
        interface_patterns = [
            ('flask', ['route', 'get', 'post', 'put', 'delete', 'patch']),
            ('fastapi', ['get', 'post', 'put', 'delete', 'patch', 'api_route']),
            ('django', ['url', 'path', 're_path']),
            ('express', ['get', 'post', 'put', 'delete', 'patch', 'use']),
            ('nestjs', ['Get', 'Post', 'Put', 'Delete', 'Patch']),
        ]

        for sym in changed_symbols:
            for _, decorators in interface_patterns:
                for dec in sym.decorators:
                    if any(d in dec.lower() for d in decorators):
                        route_info = f"{sym.kind.upper()}: {sym.full_name} (from {os.path.relpath(sym.file_path, self.project_root)})"
                        result.impacted_interfaces.append(route_info)

        for file_path in result.impacted_files:
            analysis = self.parser.parse_file(file_path)
            if analysis is None:
                continue
            for sym in analysis.symbols:
                for _, decorators in interface_patterns:
                    for dec in sym.decorators:
                        if any(d in dec.lower() for d in decorators):
                            route_info = f"{sym.kind.split('_')[0].upper() if '_' in sym.kind else sym.kind.upper()}: {sym.full_name} (from {os.path.relpath(sym.file_path, self.project_root)})"
                            if route_info not in result.impacted_interfaces:
                                result.impacted_interfaces.append(route_info)

    def get_shortest_chain(self, from_file: str, to_file: str) -> Optional[List[str]]:
        return self.engine.get_shortest_path(from_file, to_file)
