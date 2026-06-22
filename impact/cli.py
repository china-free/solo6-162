"""
CLI 入口模块
整合所有分析模块，提供命令行接口
"""
import argparse
import os
import sys
from typing import List, Optional

from .git_diff import GitDiffExtractor, ChangedFile
from .code_analyzer import CodeAnalyzer, CodeSymbol
from .dependency_graph import DependencyGraph, ImpactResult
from .test_scanner import TestScanner, TestScanResult
from .symbol_diff import SymbolDiffer, SymbolDiffResult, DeletedSymbol, RenamedSymbol
from .report import ReportGenerator


def main():
    parser = argparse.ArgumentParser(
        prog='impact-analyze',
        description='变更影响面评估与测试用例推荐工具',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
使用示例:
  impact-analyze feature-x..main
  impact-analyze develop main
  impact-analyze HEAD~5 HEAD --format json
  impact-analyze main --test-dir tests/unit tests/e2e
  impact-analyze feature-branch --output report.md --format markdown
        """,
    )

    parser.add_argument(
        'branch_spec',
        nargs='?',
        default='HEAD~1..HEAD',
        help='分支对比规范，格式: "base..head"、"base head" 或单分支名 (默认: HEAD~1..HEAD)',
    )

    parser.add_argument(
        '-C', '--repo',
        dest='repo_path',
        default='.',
        help='Git 仓库路径 (默认: 当前目录)',
    )

    parser.add_argument(
        '--test-dir',
        dest='test_dirs',
        nargs='+',
        default=None,
        help='测试目录路径，可指定多个 (默认: 自动扫描 tests/, test/, __tests__/ 等)',
    )

    parser.add_argument(
        '--source-dir',
        dest='source_dirs',
        nargs='+',
        default=None,
        help='源码目录路径，可指定多个 (默认: 整个项目)',
    )

    parser.add_argument(
        '-f', '--format',
        dest='output_format',
        choices=['terminal', 'json', 'markdown'],
        default='terminal',
        help='输出格式: terminal(彩色终端), json, markdown (默认: terminal)',
    )

    parser.add_argument(
        '-o', '--output',
        dest='output_file',
        default=None,
        help='输出到文件 (默认: 标准输出)',
    )

    parser.add_argument(
        '--no-color',
        dest='no_color',
        action='store_true',
        help='禁用彩色输出',
    )

    parser.add_argument(
        '--min-priority',
        dest='min_priority',
        choices=['high', 'medium', 'low'],
        default='low',
        help='最低推荐优先级 (默认: low 即全部显示)',
    )

    parser.add_argument(
        '-v', '--verbose',
        dest='verbose',
        action='store_true',
        help='显示详细调试信息',
    )

    args = parser.parse_args()

    try:
        exit_code = run_analysis(args)
        sys.exit(exit_code)
    except KeyboardInterrupt:
        print("\n操作已中断")
        sys.exit(130)
    except Exception as e:
        if args.verbose:
            import traceback
            traceback.print_exc()
        print(f"错误: {e}", file=sys.stderr)
        sys.exit(1)


def run_analysis(args) -> int:
    repo_path = os.path.abspath(args.repo_path)

    if not os.path.isdir(repo_path):
        print(f"错误: 路径不存在或不是目录: {repo_path}", file=sys.stderr)
        return 1

    if not os.path.isdir(os.path.join(repo_path, '.git')):
        print(f"警告: 未检测到 .git 目录，将尝试以普通目录分析", file=sys.stderr)

    if args.verbose:
        print(f"[DEBUG] 仓库路径: {repo_path}")
        print(f"[DEBUG] 分支规范: {args.branch_spec}")

    extractor = GitDiffExtractor(repo_path)
    base_branch, head_branch = extractor.parse_branch_spec(args.branch_spec)

    if args.verbose:
        print(f"[DEBUG] 解析分支: base={base_branch}, head={head_branch}")

    try:
        changed_files = extractor.get_changed_files(base_branch, head_branch)
    except Exception as e:
        print(f"Git 操作失败: {e}")
        print("尝试分析当前工作区变更...")
        changed_files = []

    if args.verbose:
        print(f"[DEBUG] 检测到 {len(changed_files)} 个变更文件")

    analyzer = CodeAnalyzer(repo_path)

    symbol_differ = SymbolDiffer(analyzer, extractor)

    changed_symbols: List[CodeSymbol] = []
    deleted_symbols: List[DeletedSymbol] = []
    renamed_symbols: List[RenamedSymbol] = []
    all_symbol_diffs: List[SymbolDiffResult] = []

    for cf in changed_files:
        if not cf.is_source_file:
            continue
        if cf.is_test_file:
            continue
        if cf.change_type == 'deleted':
            old_analysis = symbol_differ._get_old_analysis(cf, base_branch)
            if old_analysis:
                for sym in old_analysis.symbols:
                    deleted_symbols.append(DeletedSymbol(
                        symbol=sym,
                        file_path=cf.file_path,
                        reason='file_deleted',
                    ))
            continue

        if cf.change_type == 'renamed':
            old_analysis = symbol_differ._get_old_analysis(cf, base_branch)
            if old_analysis:
                for sym in old_analysis.symbols:
                    renamed_symbols.append(RenamedSymbol(
                        old_symbol=sym,
                        new_symbol=sym,
                        file_path=cf.file_path,
                        reason='file_renamed',
                    ))
            continue

        if not cf.regions:
            continue

        abs_path = cf.abs_path or os.path.join(repo_path, cf.file_path)
        abs_path = os.path.abspath(abs_path)

        if os.path.exists(abs_path):
            analysis = analyzer.analyze_file(abs_path)
            if analysis:
                changed_symbols.extend(analysis.get_changed_symbols(cf))

        diff_result = symbol_differ.diff_changed_file(cf, base_branch, head_branch)
        all_symbol_diffs.append(diff_result)

        deleted_symbols.extend(diff_result.deleted_symbols)
        renamed_symbols.extend(diff_result.renamed_symbols)

    if args.verbose:
        print(f"[DEBUG] 检测到 {len(changed_symbols)} 个变更符号")
        print(f"[DEBUG] 检测到 {len(deleted_symbols)} 个已删除符号")
        print(f"[DEBUG] 检测到 {len(renamed_symbols)} 个已重命名符号")

    dep_graph = DependencyGraph(repo_path, analyzer)

    scan_dirs = args.source_dirs or [repo_path]
    dep_graph.build([os.path.abspath(d) for d in scan_dirs])

    impact_result = dep_graph.analyze_impact(
        changed_files, changed_symbols,
        deleted_symbols=deleted_symbols,
        renamed_symbols=renamed_symbols,
    )

    if args.verbose:
        print(f"[DEBUG] 影响 {len(impact_result.impacted_files)} 个文件")

    scanner = TestScanner(repo_path, analyzer, dep_graph)

    test_dirs_abs = None
    if args.test_dirs:
        test_dirs_abs = [os.path.abspath(d) for d in args.test_dirs]

    test_files = scanner.scan(test_dirs_abs)

    if args.verbose:
        print(f"[DEBUG] 扫描到 {len(test_files)} 个测试文件")

    test_result = scanner.generate_recommendations(
        changed_files, changed_symbols, impact_result, test_files,
        deleted_symbols=deleted_symbols,
        renamed_symbols=renamed_symbols,
    )

    priority_order = {'high': 0, 'medium': 1, 'low': 2}
    min_priority_val = priority_order[args.min_priority]
    test_result.recommendations = [
        r for r in test_result.recommendations
        if priority_order[r.priority] <= min_priority_val
    ]

    reporter = ReportGenerator(repo_path, use_color=not args.no_color)

    output_stream = sys.stdout
    if args.output_file:
        output_path = os.path.abspath(args.output_file)
        output_stream = open(output_path, 'w', encoding='utf-8')
        try:
            original_stdout = sys.stdout
            sys.stdout = output_stream
            reporter.print_full_report(
                base_branch, head_branch,
                changed_files, changed_symbols,
                impact_result, test_result,
                output_format=args.output_format,
                deleted_symbols=deleted_symbols,
                renamed_symbols=renamed_symbols,
            )
        finally:
            sys.stdout = original_stdout
            output_stream.close()
            print(f"报告已写入: {output_path}")
    else:
        reporter.print_full_report(
            base_branch, head_branch,
            changed_files, changed_symbols,
            impact_result, test_result,
            output_format=args.output_format,
            deleted_symbols=deleted_symbols,
            renamed_symbols=renamed_symbols,
        )

    if not changed_files and not changed_symbols:
        return 2

    return 0


if __name__ == '__main__':
    main()
