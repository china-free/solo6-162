"""
Git 分支差异提取模块
负责解析分支对比、提取变更文件和变更范围
"""
import os
import subprocess
from dataclasses import dataclass, field
from typing import List, Dict, Optional, Tuple


@dataclass
class ChangedRegion:
    """变更区域，表示一个文件中的一段变更"""
    start_line: int
    end_line: int
    change_type: str  # 'added', 'deleted', 'modified'


@dataclass
class ChangedFile:
    """变更文件"""
    file_path: str
    change_type: str  # 'added', 'deleted', 'modified', 'renamed'
    abs_path: str = ''
    old_path: Optional[str] = None
    regions: List[ChangedRegion] = field(default_factory=list)

    @property
    def extension(self) -> str:
        _, ext = os.path.splitext(self.file_path)
        return ext.lower()

    @property
    def is_source_file(self) -> bool:
        return self.extension in {'.py', '.js', '.ts', '.jsx', '.tsx', '.java', '.go', '.rb'}

    @property
    def is_test_file(self) -> bool:
        name = os.path.basename(self.file_path).lower()
        return ('test' in name or 'spec' in name) and self.is_source_file


class GitDiffExtractor:
    """Git 分支差异提取器"""

    def __init__(self, repo_path: str = '.'):
        self.repo_path = os.path.abspath(repo_path)

    def _run_git(self, *args: str) -> str:
        """运行 git 命令并返回输出"""
        cmd = ['git', '-C', self.repo_path] + list(args)
        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding='utf-8',
                errors='ignore',
                check=False,
            )
            return result.stdout
        except Exception:
            return ''

    def parse_branch_spec(self, branch_spec: str) -> Tuple[str, str]:
        """
        解析分支对比规范
        支持格式: 'A..B', 'A...B', 'A B'
        返回: (base_branch, head_branch)
        """
        if '..' in branch_spec:
            parts = branch_spec.replace('...', '..').split('..')
            base, head = parts[0], parts[-1]
        elif ' ' in branch_spec.strip():
            base, head = branch_spec.strip().split()
        else:
            base = branch_spec.strip()
            head = 'HEAD'

        return base.strip(), head.strip()

    def get_changed_files(self, base_branch: str, head_branch: str = 'HEAD') -> List[ChangedFile]:
        """
        获取两个分支之间的所有变更文件
        """
        changed_files: Dict[str, ChangedFile] = {}

        name_status = self._run_git('diff', '--name-status', f'{base_branch}..{head_branch}')
        file_paths = self._parse_name_status(name_status)

        unified_diff = self._run_git('diff', '--unified=0', f'{base_branch}..{head_branch}')
        file_regions = self._parse_unified_diff(unified_diff)

        for fp, (ctype, old_git_path) in file_paths.items():
            change_type = 'modified'
            resolved_old_path: Optional[str] = None
            if ctype.startswith('R'):
                change_type = 'renamed'
                if old_git_path:
                    old_normalized = old_git_path.replace('/', os.sep)
                    old_abs = os.path.normpath(os.path.join(self.repo_path, old_normalized))
                    resolved_old_path = os.path.relpath(old_abs, self.repo_path)
            elif ctype == 'A':
                change_type = 'added'
            elif ctype == 'D':
                change_type = 'deleted'
            elif ctype == 'M':
                change_type = 'modified'

            normalized_path = fp.replace('/', os.sep)
            abs_path = os.path.normpath(os.path.join(self.repo_path, normalized_path))
            rel_path = os.path.relpath(abs_path, self.repo_path)

            regions = file_regions.get(fp, [])

            changed_files[rel_path] = ChangedFile(
                file_path=rel_path,
                change_type=change_type,
                abs_path=abs_path,
                old_path=resolved_old_path,
                regions=regions,
            )

        return list(changed_files.values())

    def get_file_content_at(self, ref: str, file_path: str) -> Optional[str]:
        """获取指定 commit/ref 时某个文件的内容"""
        git_path = file_path.replace(os.sep, '/')
        output = self._run_git('show', f'{ref}:{git_path}')
        if not output or output.startswith('fatal:'):
            return None
        return output

    def _parse_name_status(self, output: str) -> Dict[str, Tuple[str, Optional[str]]]:
        """解析 git diff --name-status 输出，返回 {新路径: (状态, 旧路径)}"""
        result: Dict[str, Tuple[str, Optional[str]]] = {}
        for line in output.strip().split('\n'):
            if not line.strip():
                continue
            parts = line.split('\t')
            if len(parts) >= 2:
                status = parts[0]
                new_path = parts[-1]
                old_path = None
                if len(parts) >= 3:
                    old_path = parts[-2]
                result[new_path] = (status, old_path)
        return result

    def _parse_unified_diff(self, diff_text: str) -> Dict[str, List[ChangedRegion]]:
        """解析 unified diff，提取每个文件的变更区域"""
        result: Dict[str, List[ChangedRegion]] = {}
        current_file: Optional[str] = None
        current_regions: List[ChangedRegion] = []

        lines = diff_text.split('\n')
        i = 0
        while i < len(lines):
            line = lines[i]

            if line.startswith('+++ b/') or line.startswith('+++ b\\'):
                if current_file and current_regions:
                    result[current_file] = current_regions
                current_file = line[6:].strip()
                current_regions = []
                i += 1
                continue

            if line.startswith('@@') and current_file:
                region = self._parse_hunk_header(line)
                if region:
                    current_regions.append(region)
                i += 1
                continue

            i += 1

        if current_file and current_regions:
            result[current_file] = current_regions

        return result

    def _parse_hunk_header(self, line: str) -> Optional[ChangedRegion]:
        """解析 @@ hunk 头，提取新文件的变更起始行和行数"""
        try:
            parts = line.split(' ')
            for part in parts:
                if part.startswith('+') and ',' in part:
                    nums = part[1:].split(',')
                    start_line = int(nums[0])
                    line_count = int(nums[1])
                    if line_count == 0:
                        return None
                    return ChangedRegion(
                        start_line=start_line,
                        end_line=start_line + line_count - 1,
                        change_type='modified',
                    )
                elif part.startswith('+') and ',' not in part and part[1:].isdigit():
                    start_line = int(part[1:])
                    return ChangedRegion(
                        start_line=start_line,
                        end_line=start_line,
                        change_type='modified',
                    )
        except (ValueError, IndexError):
            pass
        return None
