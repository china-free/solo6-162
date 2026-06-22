import os
import re
import ast
from dataclasses import dataclass, field
from typing import List, Dict, Optional, Set


@dataclass
class CodeSymbol:
    name: str
    kind: str
    file_path: str
    start_line: int
    end_line: int
    parent_class: Optional[str] = None
    decorators: List[str] = field(default_factory=list)

    @property
    def full_name(self) -> str:
        if self.parent_class:
            return f"{self.parent_class}.{self.name}"
        return self.name


@dataclass
class ImportInfo:
    source_module: str
    imported_names: List[str]
    import_type: str
    file_path: str
    line_number: int


@dataclass
class FileAnalysisResult:
    file_path: str
    symbols: List[CodeSymbol] = field(default_factory=list)
    imports: List[ImportInfo] = field(default_factory=list)
    referenced_names: Set[str] = field(default_factory=set)


class SymbolParser:

    SUPPORTED_EXTENSIONS = {'.py', '.js', '.ts', '.jsx', '.tsx'}

    def __init__(self, project_root: str = '.'):
        self.project_root = os.path.abspath(project_root)
        self._cache: Dict[str, FileAnalysisResult] = {}

    def parse_file(self, file_path: str) -> Optional[FileAnalysisResult]:
        abs_path = os.path.abspath(file_path)

        if abs_path in self._cache:
            return self._cache[abs_path]

        if not os.path.exists(abs_path):
            return None

        ext = os.path.splitext(abs_path)[1].lower()
        if ext not in self.SUPPORTED_EXTENSIONS:
            return None

        try:
            with open(abs_path, 'r', encoding='utf-8', errors='ignore') as f:
                source = f.read()
        except Exception:
            return None

        result = self.parse_source(source, abs_path)
        self._cache[abs_path] = result
        return result

    def parse_source(self, source: str, file_path: str) -> FileAnalysisResult:
        abs_path = os.path.abspath(file_path) if os.path.isabs(file_path) else file_path

        ext = os.path.splitext(abs_path)[1].lower()

        if ext == '.py':
            return self._parse_python(source, abs_path)
        elif ext in {'.js', '.ts', '.jsx', '.tsx'}:
            return self._parse_js_ts(source, abs_path)
        else:
            return FileAnalysisResult(file_path=abs_path)

    def resolve_module_path(self, module_name: str, source_file: str) -> Optional[str]:
        if not module_name:
            return None

        source_dir = os.path.dirname(source_file)

        if module_name.startswith('.'):
            module_path = module_name.lstrip('.')
            dots = len(module_name) - len(module_path)
            current_dir = source_dir
            for _ in range(dots - 1):
                current_dir = os.path.dirname(current_dir)
            base_path = os.path.join(current_dir, module_path)
        else:
            base_path = os.path.join(self.project_root, *module_name.split('.'))

        candidates = [
            base_path + '.py',
            base_path + '.js',
            base_path + '.ts',
            base_path + '.jsx',
            base_path + '.tsx',
            os.path.join(base_path, '__init__.py'),
            os.path.join(base_path, 'index.js'),
            os.path.join(base_path, 'index.ts'),
        ]

        for candidate in candidates:
            if os.path.exists(candidate):
                return candidate

        return None

    def _parse_python(self, source: str, file_path: str) -> FileAnalysisResult:
        result = FileAnalysisResult(file_path=file_path)

        try:
            tree = ast.parse(source, filename=file_path)
        except SyntaxError:
            return result

        result.imports = self._extract_python_imports(tree, file_path)
        result.symbols = self._extract_python_symbols(tree, file_path)
        result.referenced_names = self._extract_python_references(tree)

        return result

    def _extract_python_imports(self, tree, file_path: str) -> List[ImportInfo]:
        imports: List[ImportInfo] = []

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imports.append(ImportInfo(
                        source_module=alias.name,
                        imported_names=['*'] if alias.asname else [alias.name.split('.')[0]],
                        import_type='absolute',
                        file_path=file_path,
                        line_number=node.lineno,
                    ))
            elif isinstance(node, ast.ImportFrom):
                module = node.module or ''
                imported = [alias.name for alias in node.names]
                imports.append(ImportInfo(
                    source_module=module,
                    imported_names=imported,
                    import_type='relative' if node.level > 0 else 'absolute',
                    file_path=file_path,
                    line_number=node.lineno,
                ))

        return imports

    def _get_full_attr_name(self, node) -> str:
        if isinstance(node, ast.Name):
            return node.id
        elif isinstance(node, ast.Attribute):
            return f"{self._get_full_attr_name(node.value)}.{node.attr}"
        return ''

    def _extract_python_symbols(self, tree, file_path: str) -> List[CodeSymbol]:
        symbols: List[CodeSymbol] = []

        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                kind = 'async_function' if isinstance(node, ast.AsyncFunctionDef) else 'function'
                decorators = []
                for dec in node.decorator_list:
                    if isinstance(dec, ast.Name):
                        decorators.append(dec.id)
                    elif isinstance(dec, ast.Attribute):
                        decorators.append(f"{dec.attr}")
                        decorators.append(self._get_full_attr_name(dec))
                    elif isinstance(dec, ast.Call):
                        if isinstance(dec.func, ast.Name):
                            decorators.append(dec.func.id)
                        elif isinstance(dec.func, ast.Attribute):
                            decorators.append(dec.func.attr)
                            decorators.append(self._get_full_attr_name(dec.func))

                symbols.append(CodeSymbol(
                    name=node.name,
                    kind=kind,
                    file_path=file_path,
                    start_line=node.lineno,
                    end_line=getattr(node, 'end_lineno', node.lineno),
                    decorators=decorators,
                ))
            elif isinstance(node, ast.ClassDef):
                symbols.append(CodeSymbol(
                    name=node.name,
                    kind='class',
                    file_path=file_path,
                    start_line=node.lineno,
                    end_line=getattr(node, 'end_lineno', node.lineno),
                ))
                for item in node.body:
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        method_kind = 'async_function' if isinstance(item, ast.AsyncFunctionDef) else 'method'
                        method_decorators = []
                        for dec in item.decorator_list:
                            if isinstance(dec, ast.Name):
                                method_decorators.append(dec.id)
                        symbols.append(CodeSymbol(
                            name=item.name,
                            kind=method_kind,
                            file_path=file_path,
                            start_line=item.lineno,
                            end_line=getattr(item, 'end_lineno', item.lineno),
                            parent_class=node.name,
                            decorators=method_decorators,
                        ))

        return symbols

    def _extract_python_references(self, tree) -> Set[str]:
        references: Set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Name):
                references.add(node.id)
            elif isinstance(node, ast.Call):
                if isinstance(node.func, ast.Name):
                    references.add(node.func.id)
                elif isinstance(node.func, ast.Attribute):
                    references.add(node.func.attr)
        return references

    def _parse_js_ts(self, source: str, file_path: str) -> FileAnalysisResult:
        result = FileAnalysisResult(file_path=file_path)

        result.imports = self._extract_js_imports(source, file_path)
        result.symbols = self._extract_js_symbols(source, file_path)
        result.referenced_names = self._extract_js_references(source)

        return result

    def _extract_js_imports(self, source: str, file_path: str) -> List[ImportInfo]:
        imports: List[ImportInfo] = []

        import_patterns = [
            re.compile(r'''import\s+([\w*,\s{}]+?)\s+from\s+['"]([^'"]+)['"];?'''),
            re.compile(r'''import\s+['"]([^'"]+)['"];?'''),
            re.compile(r'''const\s+(\w+)\s*=\s*require\s*\(\s*['"]([^'"]+)['"]\s*\)'''),
        ]

        line_num = 0
        for line in source.split('\n'):
            line_num += 1
            for pattern in import_patterns:
                match = pattern.search(line)
                if match:
                    groups = match.groups()
                    if len(groups) == 2:
                        names_str, module = groups
                        names = [n.strip().strip('{}').strip()
                                 for n in names_str.split(',')
                                 if n.strip() and n.strip() != '*']
                        if not names:
                            names = ['default']
                        imports.append(ImportInfo(
                            source_module=module,
                            imported_names=names,
                            import_type='relative' if module.startswith('.') else 'absolute',
                            file_path=file_path,
                            line_number=line_num,
                        ))
                    elif len(groups) == 1:
                        imports.append(ImportInfo(
                            source_module=groups[0],
                            imported_names=['*'],
                            import_type='relative' if groups[0].startswith('.') else 'absolute',
                            file_path=file_path,
                            line_number=line_num,
                        ))
                    break

        return imports

    def _extract_js_symbols(self, source: str, file_path: str) -> List[CodeSymbol]:
        symbols: List[CodeSymbol] = []

        class_pattern = re.compile(r'''^\s*(?:export\s+)?(?:abstract\s+)?class\s+(\w+)''')
        func_patterns = [
            re.compile(r'''^\s*(?:export\s+)?(?:async\s+)?function\s+(\w+)\s*\('''),
            re.compile(r'''^\s*(?:export\s+)?const\s+(\w+)\s*=\s*(?:async\s+)?\([^)]*\)\s*=>'''),
            re.compile(r'''^\s*(?:export\s+)?const\s+(\w+)\s*=\s*(?:async\s+)?function\s*\('''),
            re.compile(r'''^\s*(?:public|private|protected|static)*\s*(?:async\s+)?(\w+)\s*\([^)]*\)\s*\{'''),
        ]

        lines = source.split('\n')
        current_class = None
        class_start = -1
        brace_count = 0
        in_class = False

        for i, line in enumerate(lines, 1):
            if class_pattern.search(line):
                current_class = class_pattern.search(line).group(1)
                class_start = i
                in_class = True
                brace_count = line.count('{') - line.count('}')
                symbols.append(CodeSymbol(
                    name=current_class,
                    kind='class',
                    file_path=file_path,
                    start_line=i,
                    end_line=i,
                ))
                continue

            if in_class:
                for pattern in func_patterns[3:4]:
                    match = pattern.search(line)
                    if match:
                        name = match.group(1)
                        if name not in ('if', 'for', 'while', 'switch', 'catch'):
                            symbols.append(CodeSymbol(
                                name=name,
                                kind='method',
                                file_path=file_path,
                                start_line=i,
                                end_line=i,
                                parent_class=current_class,
                            ))
            else:
                for pattern in func_patterns[:3]:
                    match = pattern.search(line)
                    if match:
                        kind = 'async_function' if 'async' in line else 'function'
                        symbols.append(CodeSymbol(
                            name=match.group(1),
                            kind=kind,
                            file_path=file_path,
                            start_line=i,
                            end_line=i,
                        ))
                        break

            brace_count += line.count('{') - line.count('}')
            if in_class and brace_count <= 0:
                in_class = False
                for sym in symbols:
                    if sym.name == current_class and sym.end_line == sym.start_line:
                        sym.end_line = i
                current_class = None

        return symbols

    def _extract_js_references(self, source: str) -> Set[str]:
        references: Set[str] = set()
        id_pattern = re.compile(r'\b([a-zA-Z_$][a-zA-Z0-9_$]*)\b')
        keywords = {
            'import', 'from', 'export', 'const', 'let', 'var', 'function', 'class',
            'return', 'if', 'else', 'for', 'while', 'do', 'switch', 'case', 'break',
            'continue', 'try', 'catch', 'finally', 'throw', 'new', 'this', 'super',
            'async', 'await', 'yield', 'typeof', 'instanceof', 'in', 'of', 'true',
            'false', 'null', 'undefined', 'void', 'delete', 'default', 'as', 'type',
            'interface', 'enum', 'implements', 'extends', 'private', 'protected',
            'public', 'static', 'readonly', 'abstract', 'declare', 'namespace',
        }
        for match in id_pattern.finditer(source):
            name = match.group(1)
            if name not in keywords:
                references.add(name)
        return references
