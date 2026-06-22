"""
符号差异对比模块
对比新旧版本文件中的符号，检测已删除和已重命名的符号
"""
import os
from dataclasses import dataclass, field
from typing import List, Dict, Optional, Set, Tuple
from difflib import SequenceMatcher

from .code_analyzer import CodeAnalyzer, CodeSymbol, FileAnalysisResult
from .git_diff import ChangedFile, GitDiffExtractor


@dataclass
class DeletedSymbol:
    """被删除的符号"""
    symbol: CodeSymbol
    file_path: str
    reason: str = 'deleted'


@dataclass
class RenamedSymbol:
    """被重命名的符号"""
    old_symbol: CodeSymbol
    new_symbol: CodeSymbol
    file_path: str
    confidence: float = 0.0
    reason: str = 'renamed'


@dataclass
class SymbolDiffResult:
    """符号差异对比结果"""
    deleted_symbols: List[DeletedSymbol] = field(default_factory=list)
    renamed_symbols: List[RenamedSymbol] = field(default_factory=list)
    modified_symbols: List[CodeSymbol] = field(default_factory=list)
    added_symbols: List[CodeSymbol] = field(default_factory=list)

    @property
    def has_breaking_changes(self) -> bool:
        return len(self.deleted_symbols) > 0 or len(self.renamed_symbols) > 0

    @property
    def all_old_names(self) -> Set[str]:
        names: Set[str] = set()
        for ds in self.deleted_symbols:
            names.add(ds.symbol.name)
            names.add(ds.symbol.full_name)
        for rs in self.renamed_symbols:
            names.add(rs.old_symbol.name)
            names.add(rs.old_symbol.full_name)
        return names


class SymbolDiffer:
    """符号差异对比器"""

    RENAME_SIMILARITY_THRESHOLD = 0.5

    def __init__(self, analyzer: CodeAnalyzer, extractor: GitDiffExtractor):
        self.analyzer = analyzer
        self.extractor = extractor

    def diff_changed_file(
        self,
        changed_file: ChangedFile,
        base_branch: str,
        head_branch: str,
    ) -> SymbolDiffResult:
        """
        对单个变更文件进行新旧版本符号差异对比
        """
        result = SymbolDiffResult()

        old_analysis = self._get_old_analysis(changed_file, base_branch)
        new_analysis = self._get_new_analysis(changed_file)

        if old_analysis is None and new_analysis is None:
            return result

        if old_analysis is None:
            result.added_symbols = list(new_analysis.symbols) if new_analysis else []
            return result

        if new_analysis is None:
            result.deleted_symbols = [
                DeletedSymbol(symbol=s, file_path=changed_file.file_path, reason='file_deleted')
                for s in old_analysis.symbols
            ]
            return result

        old_symbols = {s.full_name: s for s in old_analysis.symbols}
        new_symbols = {s.full_name: s for s in new_analysis.symbols}

        matched_old: Set[str] = set()
        matched_new: Set[str] = set()

        for old_name, old_sym in old_symbols.items():
            if old_name in new_symbols:
                matched_old.add(old_name)
                matched_new.add(old_name)

                if self._is_symbol_body_changed(old_sym, new_symbols[old_name]):
                    result.modified_symbols.append(new_symbols[old_name])
                continue

        deleted_candidates = {
            name: sym for name, sym in old_symbols.items()
            if name not in matched_old
        }
        added_candidates = {
            name: sym for name, sym in new_symbols.items()
            if name not in matched_new
        }

        rename_pairs = self._detect_renames(deleted_candidates, added_candidates)

        for old_name, new_name, confidence in rename_pairs:
            old_sym = old_symbols[old_name]
            new_sym = new_symbols[new_name]
            result.renamed_symbols.append(RenamedSymbol(
                old_symbol=old_sym,
                new_symbol=new_sym,
                file_path=changed_file.file_path,
                confidence=confidence,
            ))
            matched_old.add(old_name)
            matched_new.add(new_name)

        for name, sym in old_symbols.items():
            if name not in matched_old:
                result.deleted_symbols.append(DeletedSymbol(
                    symbol=sym,
                    file_path=changed_file.file_path,
                    reason='symbol_deleted',
                ))

        for name, sym in new_symbols.items():
            if name not in matched_new:
                result.added_symbols.append(sym)

        return result

    def _get_old_analysis(
        self,
        changed_file: ChangedFile,
        base_branch: str,
    ) -> Optional[FileAnalysisResult]:
        """获取旧版本的文件分析结果"""
        old_git_path = changed_file.old_path or changed_file.file_path
        old_content = self.extractor.get_file_content_at(base_branch, old_git_path)

        if old_content is None:
            old_content = self.extractor.get_file_content_at(base_branch, changed_file.file_path)

        if old_content is None:
            abs_path = changed_file.abs_path or os.path.abspath(changed_file.file_path)
            if os.path.exists(abs_path):
                try:
                    with open(abs_path, 'r', encoding='utf-8', errors='ignore') as f:
                        old_content = f.read()
                except Exception:
                    return None
            else:
                return None

        return self.analyzer.analyze_source(old_content, changed_file.abs_path or changed_file.file_path)

    def _get_new_analysis(self, changed_file: ChangedFile) -> Optional[FileAnalysisResult]:
        """获取新版本的文件分析结果"""
        abs_path = changed_file.abs_path or os.path.abspath(changed_file.file_path)

        if os.path.exists(abs_path):
            return self.analyzer.analyze_file(abs_path)

        return None

    def _is_symbol_body_changed(self, old_sym: CodeSymbol, new_sym: CodeSymbol) -> bool:
        """判断同名符号是否有内容变更"""
        if old_sym.start_line != new_sym.start_line:
            return True
        if old_sym.end_line != new_sym.end_line:
            return True
        if old_sym.decorators != new_sym.decorators:
            return True
        return False

    def _detect_renames(
        self,
        deleted: Dict[str, CodeSymbol],
        added: Dict[str, CodeSymbol],
    ) -> List[Tuple[str, str, float]]:
        """
        在已删除和已新增的符号之间检测重命名关系
        返回 [(old_name, new_name, confidence), ...]
        """
        pairs: List[Tuple[str, str, float]] = []

        deleted_by_kind: Dict[str, List[CodeSymbol]] = {}
        for name, sym in deleted.items():
            kind = f"{sym.kind}:{sym.parent_class or ''}"
            if kind not in deleted_by_kind:
                deleted_by_kind[kind] = []
            deleted_by_kind[kind].append(sym)

        added_by_kind: Dict[str, List[CodeSymbol]] = {}
        for name, sym in added.items():
            kind = f"{sym.kind}:{sym.parent_class or ''}"
            if kind not in added_by_kind:
                added_by_kind[kind] = []
            added_by_kind[kind].append(sym)

        for kind in deleted_by_kind:
            if kind not in added_by_kind:
                continue

            for old_sym in deleted_by_kind[kind]:
                best_match: Optional[Tuple[str, float]] = None
                for new_sym in added_by_kind[kind]:
                    similarity = self._compute_rename_similarity(old_sym, new_sym)
                    if similarity >= self.RENAME_SIMILARITY_THRESHOLD:
                        if best_match is None or similarity > best_match[1]:
                            best_match = (new_sym.full_name, similarity)

                if best_match:
                    pairs.append((old_sym.full_name, best_match[0], best_match[1]))

        return sorted(pairs, key=lambda p: -p[2])

    def _compute_rename_similarity(self, old_sym: CodeSymbol, new_sym: CodeSymbol) -> float:
        """
        计算两个符号可能是重命名关系的置信度
        基于：名称相似度 + 类型匹配 + 装饰器重叠 + 行数相似度
        """
        name_sim = SequenceMatcher(None, old_sym.name, new_sym.name).ratio()

        if old_sym.kind != new_sym.kind:
            name_sim *= 0.3

        if old_sym.parent_class != new_sym.parent_class:
            name_sim *= 0.5

        old_decorators = set(old_sym.decorators)
        new_decorators = set(new_sym.decorators)
        if old_decorators and new_decorators:
            deco_overlap = len(old_decorators & new_decorators) / len(old_decorators | new_decorators)
            name_sim = name_sim * 0.7 + deco_overlap * 0.3

        old_span = max(1, old_sym.end_line - old_sym.start_line)
        new_span = max(1, new_sym.end_line - new_sym.start_line)
        span_sim = 1.0 - abs(old_span - new_span) / max(old_span, new_span)
        name_sim = name_sim * 0.8 + span_sim * 0.2

        return name_sim
