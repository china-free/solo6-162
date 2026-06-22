"""
依赖关系图构建模块
构建文件间和符号间的依赖关系，支持影响面追踪
"""
import os
from dataclasses import dataclass, field
from typing import List, Dict, Set, Optional, Tuple
from collections import deque

from .code_analyzer import CodeAnalyzer, CodeSymbol, FileAnalysisResult, ImportInfo


@dataclass
class DependencyEdge:
    """依赖边"""
    from_file: str
    to_file: str
    via_symbols: List[str] = field(default_factory=list)
    edge_type: str = 'import'  # 'import', 'call', 'inheritance'


@dataclass
class ImpactResult:
    """影响分析结果"""
    changed_symbols: List[CodeSymbol] = field(default_factory=list)
    impacted_files: Set[str] = field(default_factory=set)
    impacted_symbols: List[Tuple[str, str]] = field(default_factory=list)  # (symbol_name, file_path)
    impacted_interfaces: List[str] = field(default_factory=list)
    dependency_chains: Dict[str, List[str]] = field(default_factory=dict)  # file -> [chain of dependencies]

    def add_chain(self, target_file: str, chain: List[str]):
        if target_file not in self.dependency_chains or len(chain) < len(self.dependency_chains[target_file]):
            self.dependency_chains[target_file] = chain


class DependencyGraph:
    """依赖关系图"""

    def __init__(self, project_root: str = '.', analyzer: Optional[CodeAnalyzer] = None):
        self.project_root = os.path.abspath(project_root)
        self.analyzer = analyzer or CodeAnalyzer(self.project_root)

        self.file_deps: Dict[str, Set[str]] = {}  # file -> set of files it imports
        self.file_reverse_deps: Dict[str, Set[str]] = {}  # file -> set of files that import it
        self.symbol_to_files: Dict[str, Set[str]] = {}  # symbol_name -> set of files that define it
        self.file_symbols: Dict[str, Set[str]] = {}  # file -> set of symbols defined in it
        self.edges: List[DependencyEdge] = []

        self._built = False

    def build(self, scan_dirs: Optional[List[str]] = None):
        """构建整个项目的依赖图"""
        if self._built:
            return

        scan_dirs = scan_dirs or [self.project_root]
        all_files = self._collect_source_files(scan_dirs)

        for file_path in all_files:
            self._analyze_and_register(file_path)

        self._build_reverse_dependencies()
        self._built = True

    def _collect_source_files(self, scan_dirs: List[str]) -> List[str]:
        """收集所有源文件"""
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
        """分析单个文件并注册到图中"""
        abs_path = os.path.abspath(file_path)
        analysis = self.analyzer.analyze_file(abs_path)
        if analysis is None:
            return

        self.file_deps[abs_path] = set()
        self.file_symbols[abs_path] = set()

        for sym in analysis.symbols:
            self.file_symbols[abs_path].add(sym.full_name)
            if sym.full_name not in self.symbol_to_files:
                self.symbol_to_files[sym.full_name] = set()
            self.symbol_to_files[sym.full_name].add(abs_path)
            if sym.name not in self.symbol_to_files:
                self.symbol_to_files[sym.name] = set()
            self.symbol_to_files[sym.name].add(abs_path)

        for imp in analysis.imports:
            resolved = self.analyzer.module_to_file(imp.source_module, abs_path)
            if resolved:
                resolved_abs = os.path.abspath(resolved)
                self.file_deps[abs_path].add(resolved_abs)
                self.edges.append(DependencyEdge(
                    from_file=abs_path,
                    to_file=resolved_abs,
                    via_symbols=imp.imported_names,
                    edge_type='import',
                ))

    def _build_reverse_dependencies(self):
        """构建反向依赖（谁依赖了我）"""
        self.file_reverse_deps = {}
        for file_path in self.file_deps:
            self.file_reverse_deps[file_path] = set()

        for from_file, to_files in self.file_deps.items():
            for to_file in to_files:
                if to_file not in self.file_reverse_deps:
                    self.file_reverse_deps[to_file] = set()
                self.file_reverse_deps[to_file].add(from_file)

    def analyze_impact(self, changed_files: List, changed_symbols: List[CodeSymbol]) -> ImpactResult:
        """
        分析变更影响面
        :param changed_files: List[ChangedFile] 变更文件列表
        :param changed_symbols: List[CodeSymbol] 变更的符号列表
        :return: ImpactResult
        """
        self.build()

        result = ImpactResult(changed_symbols=changed_symbols)

        changed_file_paths = set()
        for cf in changed_files:
            abs_path = cf.abs_path or os.path.join(self.project_root, cf.file_path)
            abs_path = os.path.abspath(abs_path)
            if os.path.exists(abs_path):
                changed_file_paths.add(abs_path)

        result.impacted_files = set(changed_file_paths)

        for file_path in changed_file_paths:
            self._collect_reverse_deps_bfs(file_path, result)

        for symbol in changed_symbols:
            self._collect_symbol_impact(symbol, result)

        self._detect_interfaces(changed_files, changed_symbols, result)

        return result

    def _collect_reverse_deps_bfs(self, start_file: str, result: ImpactResult):
        """广度优先搜索，收集所有反向依赖"""
        queue = deque()
        queue.append((start_file, [start_file]))
        visited = {start_file}

        while queue:
            current_file, chain = queue.popleft()

            reverse_deps = self.file_reverse_deps.get(current_file, set())
            for dep_file in reverse_deps:
                if dep_file not in visited:
                    visited.add(dep_file)
                    result.impacted_files.add(dep_file)
                    new_chain = chain + [dep_file]
                    result.add_chain(dep_file, new_chain)
                    queue.append((dep_file, new_chain))

    def _collect_symbol_impact(self, symbol: CodeSymbol, result: ImpactResult):
        """通过符号名收集影响"""
        names_to_check = [symbol.full_name, symbol.name]
        for name in names_to_check:
            defining_files = self.symbol_to_files.get(name, set())
            for def_file in defining_files:
                reverse_deps = self.file_reverse_deps.get(def_file, set())
                for dep_file in reverse_deps:
                    result.impacted_files.add(dep_file)
                    analysis = self.analyzer.analyze_file(dep_file)
                    if analysis and name in analysis.referenced_names:
                        result.impacted_symbols.append((name, dep_file))

    def _detect_interfaces(self, changed_files, changed_symbols: List[CodeSymbol], result: ImpactResult):
        """检测被影响的接口（API 路由等）"""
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
            analysis = self.analyzer.analyze_file(file_path)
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
        """获取两个文件之间的最短依赖链"""
        if from_file not in self.file_reverse_deps:
            return None

        queue = deque()
        queue.append((from_file, [from_file]))
        visited = {from_file}

        while queue:
            current_file, chain = queue.popleft()

            if current_file == to_file:
                return chain

            for dep_file in self.file_reverse_deps.get(current_file, set()):
                if dep_file not in visited:
                    visited.add(dep_file)
                    queue.append((dep_file, chain + [dep_file]))

        return None
