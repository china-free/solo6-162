"""
测试用例扫描与依赖识别模块
扫描测试目录，分析测试用例依赖，匹配受影响的代码变更
"""
import os
import re
from dataclasses import dataclass, field
from typing import List, Dict, Set, Optional, Tuple

from .code_analyzer import CodeAnalyzer, CodeSymbol, FileAnalysisResult, ImportInfo
from .dependency_graph import DependencyGraph, ImpactResult
from .git_diff import ChangedFile
from .symbol_diff import DeletedSymbol, RenamedSymbol


@dataclass
class TestCase:
    """测试用例"""
    name: str
    file_path: str
    line_number: int
    test_type: str  # 'unit', 'integration', 'e2e', 'api'
    test_framework: str  # 'pytest', 'unittest', 'jest', 'vitest', 'mocha', 'cypress'
    decorators: List[str] = field(default_factory=list)
    class_name: Optional[str] = None

    @property
    def full_name(self) -> str:
        if self.class_name:
            return f"{self.class_name}::{self.name}"
        return self.name


@dataclass
class TestFile:
    """测试文件"""
    file_path: str
    test_cases: List[TestCase] = field(default_factory=list)
    imports: List[ImportInfo] = field(default_factory=list)
    referenced_symbols: Set[str] = field(default_factory=set)
    direct_coverage: Set[str] = field(default_factory=set)  # 直接 import 的被测文件

    @property
    def framework(self) -> str:
        if self.test_cases:
            return self.test_cases[0].test_framework
        return 'unknown'


@dataclass
class TestRecommendation:
    """测试推荐结果"""
    test_file: str
    test_cases: List[str]  # 推荐运行的测试用例名
    priority: str  # 'high', 'medium', 'low'
    reason: str
    matched_symbols: List[str] = field(default_factory=list)
    dependency_chain: List[str] = field(default_factory=list)


@dataclass
class TestScanResult:
    """扫描结果"""
    test_files: List[TestFile] = field(default_factory=list)
    recommendations: List[TestRecommendation] = field(default_factory=list)


class TestScanner:
    """测试用例扫描器"""

    DEFAULT_TEST_DIRS = ['tests', 'test', '__tests__', 'spec', 'e2e', 'cypress']

    def __init__(self, project_root: str = '.', analyzer: Optional[CodeAnalyzer] = None,
                 dep_graph: Optional[DependencyGraph] = None):
        self.project_root = os.path.abspath(project_root)
        self.analyzer = analyzer or CodeAnalyzer(self.project_root)
        self.dep_graph = dep_graph or DependencyGraph(self.project_root, self.analyzer)

    def scan(self, test_dirs: Optional[List[str]] = None) -> List[TestFile]:
        """扫描测试目录"""
        test_dirs = test_dirs or self.DEFAULT_TEST_DIRS
        test_files: List[TestFile] = []

        all_dirs = []
        for d in test_dirs:
            full_path = os.path.join(self.project_root, d)
            if os.path.exists(full_path):
                all_dirs.append(full_path)

        if not all_dirs:
            all_dirs = [self.project_root]

        for test_dir in all_dirs:
            for root, dirs, filenames in os.walk(test_dir):
                dirs[:] = [d for d in dirs if d not in {'node_modules', '.git', '__pycache__', 'coverage'}]
                for filename in filenames:
                    if self._is_test_file(filename):
                        file_path = os.path.join(root, filename)
                        test_file = self._analyze_test_file(file_path)
                        if test_file:
                            test_files.append(test_file)

        if not all_dirs or not test_files:
            test_files.extend(self._scan_root_level_tests())

        return test_files

    def _scan_root_level_tests(self) -> List[TestFile]:
        """扫描项目根目录下的测试文件"""
        test_files = []
        for entry in os.listdir(self.project_root):
            full_path = os.path.join(self.project_root, entry)
            if os.path.isfile(full_path) and self._is_test_file(entry):
                tf = self._analyze_test_file(full_path)
                if tf:
                    test_files.append(tf)
        return test_files

    def _is_test_file(self, filename: str) -> bool:
        name = filename.lower()
        ext = os.path.splitext(name)[1]
        if ext not in {'.py', '.js', '.ts', '.jsx', '.tsx'}:
            return False
        test_patterns = [
            'test_', '_test.py', 'test.', '.test.',
            'spec.', '_spec.', '.spec.',
            'tests_', '_tests.',
        ]
        return any(p in name for p in test_patterns)

    def _analyze_test_file(self, file_path: str) -> Optional[TestFile]:
        """分析单个测试文件"""
        abs_path = os.path.abspath(file_path)
        analysis = self.analyzer.analyze_file(abs_path)
        if analysis is None:
            return None

        ext = os.path.splitext(abs_path)[1].lower()

        test_file = TestFile(
            file_path=abs_path,
            imports=analysis.imports,
            referenced_symbols=analysis.referenced_names,
        )

        if ext == '.py':
            test_file.test_cases = self._extract_python_tests(analysis, abs_path)
        else:
            test_file.test_cases = self._extract_js_tests(abs_path)

        test_file.direct_coverage = self._resolve_direct_coverage(test_file)

        return test_file

    def _extract_python_tests(self, analysis: FileAnalysisResult, file_path: str) -> List[TestCase]:
        """提取 Python 测试用例"""
        test_cases: List[TestCase] = []

        framework = self._detect_python_framework(analysis)

        for sym in analysis.symbols:
            if sym.kind == 'class':
                if sym.name.startswith('Test'):
                    for method_sym in analysis.symbols:
                        if (method_sym.parent_class == sym.name and
                                method_sym.name.startswith('test_')):
                            test_cases.append(TestCase(
                                name=method_sym.name,
                                file_path=file_path,
                                line_number=method_sym.start_line,
                                test_type=self._infer_test_type(file_path, method_sym.name),
                                test_framework=framework,
                                class_name=sym.name,
                                decorators=method_sym.decorators,
                            ))
            elif sym.kind in {'function', 'async_function'} and sym.name.startswith('test_'):
                test_cases.append(TestCase(
                    name=sym.name,
                    file_path=file_path,
                    line_number=sym.start_line,
                    test_type=self._infer_test_type(file_path, sym.name),
                    test_framework=framework,
                    decorators=sym.decorators,
                ))

        return test_cases

    def _detect_python_framework(self, analysis: FileAnalysisResult) -> str:
        for imp in analysis.imports:
            if 'pytest' in imp.source_module:
                return 'pytest'
            if 'unittest' in imp.source_module:
                return 'unittest'
        return 'pytest'

    def _extract_js_tests(self, file_path: str) -> List[TestCase]:
        """提取 JS/TS 测试用例（基于正则）"""
        test_cases: List[TestCase] = []
        framework = self._detect_js_framework(file_path)

        try:
            with open(file_path, 'r', encoding='utf-8', errors='ignore') as f:
                content = f.read()
        except Exception:
            return test_cases

        test_patterns = [
            re.compile(r'''(?:describe|it|test)\s*\(\s*['"`]([^'"`]+)['"`]'''),
            re.compile(r'''(?:describe\.only|it\.only|test\.only)\s*\(\s*['"`]([^'"`]+)['"`]'''),
            re.compile(r'''(?:context|suite|specify)\s*\(\s*['"`]([^'"`]+)['"`]'''),
        ]

        line_num = 0
        for line in content.split('\n'):
            line_num += 1
            for pattern in test_patterns:
                match = pattern.search(line)
                if match:
                    name = match.group(1)
                    test_cases.append(TestCase(
                        name=name,
                        file_path=file_path,
                        line_number=line_num,
                        test_type=self._infer_test_type(file_path, name),
                        test_framework=framework,
                    ))
                    break

        return test_cases

    def _detect_js_framework(self, file_path: str) -> str:
        dir_name = os.path.dirname(file_path).lower()
        if 'cypress' in dir_name:
            return 'cypress'
        package_paths = [
            os.path.join(self.project_root, 'package.json'),
        ]
        for pp in package_paths:
            if os.path.exists(pp):
                try:
                    with open(pp, 'r', encoding='utf-8') as f:
                        content = f.read()
                        if 'vitest' in content:
                            return 'vitest'
                        if 'jest' in content:
                            return 'jest'
                        if 'mocha' in content:
                            return 'mocha'
                except Exception:
                    pass
        return 'jest'

    def _infer_test_type(self, file_path: str, test_name: str) -> str:
        """推断测试类型"""
        path_lower = file_path.lower()
        name_lower = test_name.lower()

        if 'e2e' in path_lower or 'end_to_end' in path_lower:
            return 'e2e'
        if 'api' in path_lower or 'api' in name_lower:
            return 'api'
        if 'integration' in path_lower or 'int_' in name_lower:
            return 'integration'
        return 'unit'

    def _resolve_direct_coverage(self, test_file: TestFile) -> Set[str]:
        """解析测试文件直接覆盖的被测文件"""
        coverage: Set[str] = set()
        for imp in test_file.imports:
            resolved = self.analyzer.module_to_file(imp.source_module, test_file.file_path)
            if resolved:
                coverage.add(os.path.abspath(resolved))
        return coverage

    def generate_recommendations(
        self,
        changed_files: List[ChangedFile],
        changed_symbols: List[CodeSymbol],
        impact_result: ImpactResult,
        test_files: Optional[List[TestFile]] = None,
        deleted_symbols: Optional[List[DeletedSymbol]] = None,
        renamed_symbols: Optional[List[RenamedSymbol]] = None,
    ) -> TestScanResult:
        """生成测试推荐"""
        if test_files is None:
            test_files = self.scan()

        self.dep_graph.build()

        deleted_symbols = deleted_symbols or []
        renamed_symbols = renamed_symbols or []

        changed_file_paths: Set[str] = set()
        for cf in changed_files:
            abs_path = cf.abs_path or os.path.join(self.project_root, cf.file_path)
            abs_path = os.path.abspath(abs_path)
            if os.path.exists(abs_path):
                changed_file_paths.add(abs_path)
        changed_symbol_names = {s.full_name for s in changed_symbols} | {s.name for s in changed_symbols}

        deleted_old_names: Set[str] = set()
        for ds in deleted_symbols:
            deleted_old_names.add(ds.symbol.full_name)
            deleted_old_names.add(ds.symbol.name)

        renamed_old_names: Set[str] = set()
        renamed_name_map: Dict[str, str] = {}
        for rs in renamed_symbols:
            renamed_old_names.add(rs.old_symbol.full_name)
            renamed_old_names.add(rs.old_symbol.name)
            renamed_name_map[rs.old_symbol.name] = rs.new_symbol.name
            renamed_name_map[rs.old_symbol.full_name] = rs.new_symbol.full_name

        result = TestScanResult(test_files=test_files)

        for test_file in test_files:
            recommendation = self._match_test_file(
                test_file,
                changed_file_paths,
                changed_symbols,
                changed_symbol_names,
                impact_result,
                deleted_old_names=deleted_old_names,
                renamed_old_names=renamed_old_names,
                renamed_name_map=renamed_name_map,
            )
            if recommendation:
                result.recommendations.append(recommendation)

        result.recommendations.sort(key=lambda r: {
            'high': 0, 'medium': 1, 'low': 2
        }[r.priority])

        return result

    def _match_test_file(
        self,
        test_file: TestFile,
        changed_file_paths: Set[str],
        changed_symbols: List[CodeSymbol],
        changed_symbol_names: Set[str],
        impact_result: ImpactResult,
        deleted_old_names: Optional[Set[str]] = None,
        renamed_old_names: Optional[Set[str]] = None,
        renamed_name_map: Optional[Dict[str, str]] = None,
    ) -> Optional[TestRecommendation]:
        """匹配单个测试文件与变更"""
        abs_test_path = os.path.abspath(test_file.file_path)

        matched_symbols: List[str] = []
        priority = 'low'
        reason_parts: List[str] = []

        direct_hit = changed_file_paths & test_file.direct_coverage
        if direct_hit:
            priority = 'high'
            reason_parts.append(f"直接测试了 {len(direct_hit)} 个变更文件")

        if abs_test_path in impact_result.impacted_files:
            if priority != 'high':
                priority = 'medium'
            chain = impact_result.dependency_chains.get(abs_test_path, [])
            if chain:
                rel_chain = [os.path.relpath(p, self.project_root) for p in chain]
                reason_parts.append(f"依赖链: {' → '.join(rel_chain)}")

        for sym_name in changed_symbol_names:
            if sym_name in test_file.referenced_symbols:
                matched_symbols.append(sym_name)
                if priority == 'low':
                    priority = 'medium'

        deleted_old_names = deleted_old_names or set()
        renamed_old_names = renamed_old_names or set()
        renamed_name_map = renamed_name_map or {}

        matched_deleted: List[str] = []
        for old_name in deleted_old_names:
            if old_name in test_file.referenced_symbols:
                matched_deleted.append(old_name)
                priority = 'high'

        if matched_deleted:
            reason_parts.append(
                f"引用了已删除的符号: {', '.join(matched_deleted[:5])}"
            )

        matched_renamed: List[str] = []
        for old_name in renamed_old_names:
            if old_name in test_file.referenced_symbols:
                new_name = renamed_name_map.get(old_name, old_name)
                matched_renamed.append(f"{old_name}->{new_name}")
                priority = 'high'

        if matched_renamed:
            reason_parts.append(
                f"引用了已重命名的符号: {', '.join(matched_renamed[:5])}"
            )

        if matched_symbols:
            reason_parts.append(f"引用了被改动的符号: {', '.join(matched_symbols[:5])}")

        if not reason_parts and not direct_hit and abs_test_path not in impact_result.impacted_files:
            return None

        test_case_names = [tc.full_name for tc in test_file.test_cases]

        return TestRecommendation(
            test_file=os.path.relpath(abs_test_path, self.project_root),
            test_cases=test_case_names,
            priority=priority,
            reason='; '.join(reason_parts) if reason_parts else '间接依赖变更代码',
            matched_symbols=matched_symbols + matched_deleted + matched_renamed,
            dependency_chain=impact_result.dependency_chains.get(abs_test_path, []),
        )
