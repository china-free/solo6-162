"""
终端报告生成模块
提供彩色终端输出和结构化报告
"""
import os
from typing import List, Optional, Dict, Any

try:
    from colorama import Fore, Style, Back, init
    init(autoreset=True)
    COLOR_AVAILABLE = True
except ImportError:
    COLOR_AVAILABLE = False

    class _DummyFore:
        RED = GREEN = YELLOW = BLUE = MAGENTA = CYAN = WHITE = RESET = ''
    class _DummyStyle:
        BRIGHT = DIM = NORMAL = RESET_ALL = ''
    class _DummyBack:
        RED = GREEN = YELLOW = BLUE = MAGENTA = CYAN = WHITE = RESET = ''
    Fore = _DummyFore()
    Style = _DummyStyle()
    Back = _DummyBack()

try:
    from tabulate import tabulate
    TABULATE_AVAILABLE = True
except ImportError:
    TABULATE_AVAILABLE = False

    def tabulate(data, headers=None, tablefmt='simple'):
        if headers:
            result = ['  '.join(str(h) for h in headers)]
            result.append('-' * len(result[0]))
        else:
            result = []
        for row in data:
            result.append('  '.join(str(cell) for cell in row))
        return '\n'.join(result)


from .git_adapter import ChangedFile
from .symbol_parser import CodeSymbol
from .dependency_graph import ImpactResult
from .test_scanner import TestScanResult, TestRecommendation, TestCase
from .symbol_diff import DeletedSymbol, RenamedSymbol


class ReportGenerator:
    """报告生成器"""

    def __init__(self, project_root: str = '.', use_color: bool = True):
        self.project_root = os.path.abspath(project_root)
        self.use_color = use_color and COLOR_AVAILABLE

    def _color(self, text: str, color: str, style: str = '') -> str:
        if not self.use_color:
            return text
        return f"{style}{color}{text}{Style.RESET_ALL}"

    def _relpath(self, path: str) -> str:
        try:
            return os.path.relpath(path, self.project_root)
        except ValueError:
            return path

    def print_full_report(
        self,
        base_branch: str,
        head_branch: str,
        changed_files: List[ChangedFile],
        changed_symbols: List[CodeSymbol],
        impact_result: ImpactResult,
        test_result: TestScanResult,
        output_format: str = 'terminal',
        deleted_symbols: Optional[List[DeletedSymbol]] = None,
        renamed_symbols: Optional[List[RenamedSymbol]] = None,
    ):
        """打印完整报告"""
        deleted_symbols = deleted_symbols or []
        renamed_symbols = renamed_symbols or []

        if output_format == 'json':
            self._print_json_report(
                base_branch, head_branch, changed_files,
                changed_symbols, impact_result, test_result,
                deleted_symbols, renamed_symbols,
            )
            return

        if output_format == 'markdown':
            self._print_markdown_report(
                base_branch, head_branch, changed_files,
                changed_symbols, impact_result, test_result,
                deleted_symbols, renamed_symbols,
            )
            return

        self._print_terminal_report(
            base_branch, head_branch, changed_files,
            changed_symbols, impact_result, test_result,
            deleted_symbols, renamed_symbols,
        )

    def _print_terminal_report(
        self,
        base_branch: str,
        head_branch: str,
        changed_files: List[ChangedFile],
        changed_symbols: List[CodeSymbol],
        impact_result: ImpactResult,
        test_result: TestScanResult,
        deleted_symbols: Optional[List[DeletedSymbol]] = None,
        renamed_symbols: Optional[List[RenamedSymbol]] = None,
    ):
        """打印终端友好的彩色报告"""
        deleted_symbols = deleted_symbols or []
        renamed_symbols = renamed_symbols or []

        sep = '=' * 80
        thin_sep = '-' * 80

        print()
        print(self._color(sep, Fore.CYAN, Style.BRIGHT))
        title = f"  变更影响面评估报告"
        print(self._color(title, Fore.CYAN, Style.BRIGHT))
        subtitle = f"  对比: {base_branch}  ←  {head_branch}"
        print(self._color(subtitle, Fore.WHITE, Style.DIM))
        print(self._color(sep, Fore.CYAN, Style.BRIGHT))
        print()

        self._section_changed_files(changed_files, thin_sep)
        self._section_changed_symbols(changed_symbols, thin_sep)
        self._section_deleted_symbols(deleted_symbols, thin_sep)
        self._section_renamed_symbols(renamed_symbols, thin_sep)
        self._section_impacted_interfaces(impact_result, thin_sep)
        self._section_impact_summary(impact_result, thin_sep)
        self._section_test_recommendations(test_result, thin_sep)
        self._section_run_commands(test_result, thin_sep)

        print(self._color(sep, Fore.CYAN, Style.BRIGHT))
        self._print_summary_stats(changed_files, changed_symbols, impact_result, test_result, deleted_symbols, renamed_symbols)
        print(self._color(sep, Fore.CYAN, Style.BRIGHT))
        print()

    def _section_changed_files(self, changed_files: List[ChangedFile], thin_sep: str):
        print(self._color("📁 变更文件列表", Fore.YELLOW, Style.BRIGHT))
        print(thin_sep)

        if not changed_files:
            print(self._color("  未检测到变更文件", Fore.RED))
            print()
            return

        source_files = [cf for cf in changed_files if cf.is_source_file]
        test_files = [cf for cf in changed_files if cf.is_test_file]
        other_files = [cf for cf in changed_files if not cf.is_source_file and not cf.is_test_file]

        headers = ['类型', '变更类型', '文件路径', '变更区域数']
        rows = []

        for cf in sorted(source_files, key=lambda x: x.file_path):
            rows.append([
                self._color('源码', Fore.GREEN),
                self._color_change_type(cf.change_type),
                self._relpath(cf.file_path),
                len(cf.regions),
            ])

        for cf in sorted(test_files, key=lambda x: x.file_path):
            rows.append([
                self._color('测试', Fore.BLUE),
                self._color_change_type(cf.change_type),
                self._relpath(cf.file_path),
                len(cf.regions),
            ])

        for cf in sorted(other_files, key=lambda x: x.file_path):
            rows.append([
                self._color('其他', Fore.WHITE),
                self._color_change_type(cf.change_type),
                self._relpath(cf.file_path),
                len(cf.regions),
            ])

        print(tabulate(rows, headers=headers, tablefmt='simple'))
        print()

    def _color_change_type(self, change_type: str) -> str:
        color_map = {
            'added': (Fore.GREEN, '新增'),
            'deleted': (Fore.RED, '删除'),
            'modified': (Fore.YELLOW, '修改'),
            'renamed': (Fore.MAGENTA, '重命名'),
        }
        color, label = color_map.get(change_type, (Fore.WHITE, change_type))
        return self._color(label, color)

    def _section_changed_symbols(self, changed_symbols: List[CodeSymbol], thin_sep: str):
        print(self._color("🔧 被改动的函数/类/方法", Fore.YELLOW, Style.BRIGHT))
        print(thin_sep)

        if not changed_symbols:
            print(self._color("  未在源码变更区域内检测到符号定义", Fore.WHITE, Style.DIM))
            print()
            return

        headers = ['类型', '符号名', '所属类', '文件', '行号']
        rows = []

        kind_map = {
            'function': ('函数', Fore.CYAN),
            'async_function': ('异步函数', Fore.CYAN),
            'class': ('类', Fore.MAGENTA),
            'method': ('方法', Fore.GREEN),
        }

        for sym in sorted(changed_symbols, key=lambda s: (s.file_path, s.start_line)):
            kind_label, kind_color = kind_map.get(sym.kind, (sym.kind, Fore.WHITE))
            rows.append([
                self._color(kind_label, kind_color),
                self._color(sym.name, Fore.WHITE, Style.BRIGHT),
                sym.parent_class or '-',
                self._relpath(sym.file_path),
                f"L{sym.start_line}-L{sym.end_line}",
            ])

        print(tabulate(rows, headers=headers, tablefmt='simple'))
        print()

    def _section_deleted_symbols(self, deleted_symbols: List[DeletedSymbol], thin_sep: str):
        if not deleted_symbols:
            return

        print(self._color("🗑️ 已删除的函数/类（下游可能受影响！）", Fore.RED, Style.BRIGHT))
        print(thin_sep)

        headers = ['类型', '符号名', '所属类', '原文件', '行号', '原因']
        rows = []

        for ds in deleted_symbols:
            sym = ds.symbol
            kind_map = {
                'function': '函数', 'async_function': '异步函数',
                'class': '类', 'method': '方法',
            }
            kind_label = kind_map.get(sym.kind, sym.kind)
            rows.append([
                self._color(kind_label, Fore.RED),
                self._color(sym.name, Fore.RED, Style.BRIGHT),
                sym.parent_class or '-',
                self._relpath(sym.file_path),
                f"L{sym.start_line}-L{sym.end_line}",
                ds.reason,
            ])

        print(tabulate(rows, headers=headers, tablefmt='simple'))
        print()
        print(self._color("  ⚠️ 以上符号已被删除，依赖它们的下游代码可能需要更新！", Fore.RED, Style.BRIGHT))
        print()

    def _section_renamed_symbols(self, renamed_symbols: List[RenamedSymbol], thin_sep: str):
        if not renamed_symbols:
            return

        print(self._color("✏️ 已重命名的函数/类（下游引用可能需要更新）", Fore.YELLOW, Style.BRIGHT))
        print(thin_sep)

        headers = ['类型', '旧名称', '新名称', '所属类', '文件', '置信度']
        rows = []

        for rs in renamed_symbols:
            old_sym = rs.old_symbol
            new_sym = rs.new_symbol
            kind_map = {
                'function': '函数', 'async_function': '异步函数',
                'class': '类', 'method': '方法',
            }
            kind_label = kind_map.get(old_sym.kind, old_sym.kind)
            confidence = f"{rs.confidence:.0%}" if rs.confidence > 0 else '-'
            rows.append([
                self._color(kind_label, Fore.YELLOW),
                self._color(old_sym.name, Fore.RED, Style.BRIGHT),
                self._color(new_sym.name, Fore.GREEN, Style.BRIGHT),
                old_sym.parent_class or '-',
                self._relpath(rs.file_path),
                confidence,
            ])

        print(tabulate(rows, headers=headers, tablefmt='simple'))
        print()
        print(self._color("  ⚠️ 以上符号已被重命名，使用旧名称的下游代码可能需要更新！", Fore.YELLOW, Style.BRIGHT))
        print()

    def _section_impacted_interfaces(self, impact_result: ImpactResult, thin_sep: str):
        if not impact_result.impacted_interfaces:
            return

        print(self._color("🌐 受影响的接口/路由", Fore.YELLOW, Style.BRIGHT))
        print(thin_sep)

        for iface in impact_result.impacted_interfaces:
            parts = iface.split(': ', 1)
            if len(parts) == 2:
                method = self._color(parts[0], Fore.RED, Style.BRIGHT)
                rest = parts[1]
                print(f"  {method}  {rest}")
            else:
                print(f"  {iface}")
        print()

    def _section_impact_summary(self, impact_result: ImpactResult, thin_sep: str):
        print(self._color("📊 影响面概览", Fore.YELLOW, Style.BRIGHT))
        print(thin_sep)

        total_impacted = len(impact_result.impacted_files)
        print(f"  受影响的文件总数: {self._color(str(total_impacted), Fore.CYAN, Style.BRIGHT)}")

        if impact_result.impacted_symbols:
            print(f"  受影响的符号引用: {self._color(str(len(impact_result.impacted_symbols)), Fore.CYAN)}")

        print()

        if impact_result.dependency_chains:
            print(self._color("  关键依赖链:", Fore.WHITE, Style.DIM))
            sorted_chains = sorted(
                impact_result.dependency_chains.items(),
                key=lambda x: len(x[1]),
                reverse=True
            )
            for target, chain in sorted_chains[:5]:
                rel_chain = [self._relpath(p) for p in chain]
                chain_str = ' → '.join(
                    self._color(p, Fore.CYAN) if i == len(rel_chain) - 1 else p
                    for i, p in enumerate(rel_chain)
                )
                print(f"    ... {chain_str}")
            print()

    def _section_test_recommendations(self, test_result: TestScanResult, thin_sep: str):
        print(self._color("🧪 推荐回归测试", Fore.YELLOW, Style.BRIGHT))
        print(thin_sep)

        if not test_result.recommendations:
            print(self._color("  未找到相关测试用例（可能需要补充测试）", Fore.RED))
            print()
            return

        high_recs = [r for r in test_result.recommendations if r.priority == 'high']
        medium_recs = [r for r in test_result.recommendations if r.priority == 'medium']
        low_recs = [r for r in test_result.recommendations if r.priority == 'low']

        total_cases = sum(len(r.test_cases) for r in test_result.recommendations)

        priority_summary = (
            f"共找到 {self._color(str(len(test_result.recommendations)), Fore.CYAN, Style.BRIGHT)} "
            f"个测试文件，建议运行 {self._color(str(total_cases), Fore.GREEN, Style.BRIGHT)} 个测试用例"
        )
        print(f"  {priority_summary}")
        print()

        if high_recs:
            print(self._color("  🔴 高优先级 (直接测试变更代码):", Fore.RED, Style.BRIGHT))
            self._print_rec_group(high_recs)

        if medium_recs:
            print(self._color("  🟡 中优先级 (间接依赖变更代码):", Fore.YELLOW, Style.BRIGHT))
            self._print_rec_group(medium_recs)

        if low_recs:
            print(self._color("  🟢 低优先级 (弱相关):", Fore.GREEN, Style.BRIGHT))
            self._print_rec_group(low_recs, show_cases=False)

    def _print_rec_group(self, recs: List[TestRecommendation], show_cases: bool = True):
        for rec in recs:
            print(f"    📄 {self._color(rec.test_file, Fore.WHITE, Style.BRIGHT)}")
            print(f"       原因: {self._color(rec.reason, Fore.WHITE, Style.DIM)}")
            if show_cases and rec.test_cases:
                cases_preview = rec.test_cases[:5]
                extra = '' if len(rec.test_cases) <= 5 else f' ... (共 {len(rec.test_cases)} 个)'
                print(f"       用例: {', '.join(self._color(c, Fore.CYAN) for c in cases_preview)}{extra}")
        print()

    def _section_run_commands(self, test_result: TestScanResult, thin_sep: str):
        if not test_result.recommendations:
            return

        print(self._color("⚡ 快速执行命令", Fore.YELLOW, Style.BRIGHT))
        print(thin_sep)

        frameworks = {}
        for rec in test_result.recommendations:
            for tf in test_result.test_files:
                if self._relpath(tf.file_path) == rec.test_file:
                    fw = tf.framework
                    if fw not in frameworks:
                        frameworks[fw] = []
                    if rec.test_file not in frameworks[fw]:
                        frameworks[fw].append(rec.test_file)
                    break

        for fw, files in frameworks.items():
            cmd = self._build_run_command(fw, files)
            if cmd:
                print(f"  {self._color('$', Fore.GREEN)} {self._color(cmd, Fore.WHITE, Style.BRIGHT)}")
        print()

    def _build_run_command(self, framework: str, test_files: List[str]) -> Optional[str]:
        if framework == 'pytest':
            return f"pytest -v {' '.join(test_files)}"
        elif framework == 'unittest':
            return f"python -m unittest {' '.join(test_files)}"
        elif framework == 'jest':
            return f"npx jest {' '.join(test_files)} --verbose"
        elif framework == 'vitest':
            return f"npx vitest run {' '.join(test_files)}"
        elif framework == 'mocha':
            return f"npx mocha {' '.join(test_files)}"
        elif framework == 'cypress':
            return f"npx cypress run --spec {','.join(test_files)}"
        return None

    def _print_summary_stats(
        self,
        changed_files: List[ChangedFile],
        changed_symbols: List[CodeSymbol],
        impact_result: ImpactResult,
        test_result: TestScanResult,
        deleted_symbols: Optional[List[DeletedSymbol]] = None,
        renamed_symbols: Optional[List[RenamedSymbol]] = None,
    ):
        deleted_symbols = deleted_symbols or []
        renamed_symbols = renamed_symbols or []

        source_count = sum(1 for cf in changed_files if cf.is_source_file)
        test_count = sum(1 for cf in changed_files if cf.is_test_file)
        high_recs = sum(1 for r in test_result.recommendations if r.priority == 'high')
        total_cases = sum(len(r.test_cases) for r in test_result.recommendations)

        stats = [
            ("变更文件", f"{len(changed_files)} 个 (源码 {source_count}, 测试 {test_count})"),
            ("变更符号", f"{len(changed_symbols)} 个函数/类"),
            ("已删除符号", f"{len(deleted_symbols)} 个" + (self._color(" ⚠️", Fore.RED) if deleted_symbols else "")),
            ("已重命名符号", f"{len(renamed_symbols)} 个" + (self._color(" ⚠️", Fore.YELLOW) if renamed_symbols else "")),
            ("影响范围", f"{len(impact_result.impacted_files)} 个文件"),
            ("受影响接口", f"{len(impact_result.impacted_interfaces)} 个"),
            ("推荐测试", f"{len(test_result.recommendations)} 个文件 / {total_cases} 个用例"),
            ("高优先级", f"{high_recs} 个测试文件"),
        ]

        print()
        print(self._color("  📋 统计摘要", Fore.CYAN, Style.BRIGHT))
        for label, value in stats:
            print(f"    {label}: {value}")
        print()

    def _print_json_report(
        self,
        base_branch: str,
        head_branch: str,
        changed_files: List[ChangedFile],
        changed_symbols: List[CodeSymbol],
        impact_result: ImpactResult,
        test_result: TestScanResult,
        deleted_symbols: Optional[List[DeletedSymbol]] = None,
        renamed_symbols: Optional[List[RenamedSymbol]] = None,
    ):
        import json

        deleted_symbols = deleted_symbols or []
        renamed_symbols = renamed_symbols or []

        report = {
            'base_branch': base_branch,
            'head_branch': head_branch,
            'changed_files': [
                {
                    'path': self._relpath(cf.file_path),
                    'change_type': cf.change_type,
                    'is_source': cf.is_source_file,
                    'is_test': cf.is_test_file,
                    'regions': [{'start': r.start_line, 'end': r.end_line, 'type': r.change_type} for r in cf.regions],
                }
                for cf in changed_files
            ],
            'changed_symbols': [
                {
                    'name': s.name,
                    'full_name': s.full_name,
                    'kind': s.kind,
                    'parent_class': s.parent_class,
                    'file': self._relpath(s.file_path),
                    'start_line': s.start_line,
                    'end_line': s.end_line,
                }
                for s in changed_symbols
            ],
            'deleted_symbols': [
                {
                    'name': ds.symbol.name,
                    'full_name': ds.symbol.full_name,
                    'kind': ds.symbol.kind,
                    'parent_class': ds.symbol.parent_class,
                    'file': self._relpath(ds.symbol.file_path),
                    'reason': ds.reason,
                }
                for ds in deleted_symbols
            ],
            'renamed_symbols': [
                {
                    'old_name': rs.old_symbol.name,
                    'new_name': rs.new_symbol.name,
                    'old_full_name': rs.old_symbol.full_name,
                    'new_full_name': rs.new_symbol.full_name,
                    'kind': rs.old_symbol.kind,
                    'file': self._relpath(rs.file_path),
                    'confidence': rs.confidence,
                }
                for rs in renamed_symbols
            ],
            'impacted_files': [self._relpath(p) for p in impact_result.impacted_files],
            'impacted_interfaces': impact_result.impacted_interfaces,
            'test_recommendations': [
                {
                    'test_file': r.test_file,
                    'priority': r.priority,
                    'reason': r.reason,
                    'test_cases': r.test_cases,
                    'matched_symbols': r.matched_symbols,
                }
                for r in test_result.recommendations
            ],
        }

        print(json.dumps(report, ensure_ascii=False, indent=2))

    def _print_markdown_report(
        self,
        base_branch: str,
        head_branch: str,
        changed_files: List[ChangedFile],
        changed_symbols: List[CodeSymbol],
        impact_result: ImpactResult,
        test_result: TestScanResult,
        deleted_symbols: Optional[List[DeletedSymbol]] = None,
        renamed_symbols: Optional[List[RenamedSymbol]] = None,
    ):
        deleted_symbols = deleted_symbols or []
        renamed_symbols = renamed_symbols or []

        lines = []
        lines.append(f"# 变更影响面评估报告")
        lines.append("")
        lines.append(f"> 对比范围: `{base_branch}` ← `{head_branch}`")
        lines.append("")

        lines.append("## 📁 变更文件")
        lines.append("")
        lines.append("| 类型 | 变更类型 | 文件路径 |")
        lines.append("|------|----------|----------|")
        for cf in sorted(changed_files, key=lambda x: x.file_path):
            ftype = '源码' if cf.is_source_file else ('测试' if cf.is_test_file else '其他')
            lines.append(f"| {ftype} | {cf.change_type} | `{self._relpath(cf.file_path)}` |")
        lines.append("")

        if changed_symbols:
            lines.append("## 🔧 被改动的符号")
            lines.append("")
            lines.append("| 类型 | 符号名 | 所属类 | 文件 | 行号 |")
            lines.append("|------|--------|--------|------|------|")
            for sym in changed_symbols:
                lines.append(f"| {sym.kind} | `{sym.name}` | {sym.parent_class or '-'} | `{self._relpath(sym.file_path)}` | L{sym.start_line}-L{sym.end_line} |")
            lines.append("")

        if deleted_symbols:
            lines.append("## 🗑️ 已删除的符号 ⚠️")
            lines.append("")
            lines.append("| 类型 | 符号名 | 所属类 | 文件 | 行号 | 原因 |")
            lines.append("|------|--------|--------|------|------|------|")
            for ds in deleted_symbols:
                sym = ds.symbol
                lines.append(f"| {sym.kind} | `{sym.name}` | {sym.parent_class or '-'} | `{self._relpath(sym.file_path)}` | L{sym.start_line}-L{sym.end_line} | {ds.reason} |")
            lines.append("")
            lines.append("> ⚠️ 以上符号已被删除，依赖它们的下游代码可能需要更新！")
            lines.append("")

        if renamed_symbols:
            lines.append("## ✏️ 已重命名的符号 ⚠️")
            lines.append("")
            lines.append("| 类型 | 旧名称 | 新名称 | 文件 | 置信度 |")
            lines.append("|------|--------|--------|------|--------|")
            for rs in renamed_symbols:
                confidence = f"{rs.confidence:.0%}" if rs.confidence > 0 else '-'
                lines.append(f"| {rs.old_symbol.kind} | `{rs.old_symbol.name}` | `{rs.new_symbol.name}` | `{self._relpath(rs.file_path)}` | {confidence} |")
            lines.append("")
            lines.append("> ⚠️ 以上符号已被重命名，使用旧名称的下游代码可能需要更新！")
            lines.append("")

        if impact_result.impacted_interfaces:
            lines.append("## 🌐 受影响的接口")
            lines.append("")
            for iface in impact_result.impacted_interfaces:
                lines.append(f"- `{iface}`")
            lines.append("")

        lines.append("## 🧪 推荐测试")
        lines.append("")
        lines.append(f"共推荐 **{len(test_result.recommendations)}** 个测试文件，**{sum(len(r.test_cases) for r in test_result.recommendations)}** 个测试用例。")
        lines.append("")

        for priority in ['high', 'medium', 'low']:
            label_map = {'high': '🔴 高优先级', 'medium': '🟡 中优先级', 'low': '🟢 低优先级'}
            recs = [r for r in test_result.recommendations if r.priority == priority]
            if recs:
                lines.append(f"### {label_map[priority]}")
                lines.append("")
                for rec in recs:
                    lines.append(f"- **{rec.test_file}**")
                    lines.append(f"  - 原因: {rec.reason}")
                    if rec.test_cases:
                        lines.append(f"  - 用例数: {len(rec.test_cases)}")
                lines.append("")

        print('\n'.join(lines))
