"""密钥扫描：公开仓库前确认没有把 API key / token / 私钥带进去。

只查密钥类内容（高德、LLM 网关、GitHub、AWS、私钥块等），不处理店名、
地址、电话等业务数据——那些属于采集结果，本来就该进仓库。

用法::

    python scripts/scan_secrets.py            # 扫描将被 git 跟踪的文件
    python scripts/scan_secrets.py --all      # 连被 gitignore 的文件一起扫（本地自查用）

发现命中返回 1，供 CI 卡口使用。`yewuxi/data/.amap_key`、`.llm_key` 这类
只存本地的密钥文件已在 .gitignore 中，默认不会被扫到。
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent
BINARY_SUFFIXES = {'.png', '.jpg', '.jpeg', '.gif', '.webp', '.ico', '.pdf', '.zip', '.sqlite3', '.pyc'}
SKIP_DIRS = {'__pycache__', 'node_modules', '.git', 'vendor'}

# 高置信度：出现即视为泄漏
HIGH = [
    (re.compile(r'-----BEGIN [A-Z ]*PRIVATE KEY-----'), '私钥块'),
    (re.compile(r'\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}'), 'GitHub token'),
    (re.compile(r'\bgithub_pat_[A-Za-z0-9_]{20,}'), 'GitHub fine-grained token'),
    (re.compile(r'\bsk-[A-Za-z0-9]{20,}'), 'OpenAI 风格 key'),
    (re.compile(r'\bAKIA[0-9A-Z]{16}\b'), 'AWS access key'),
    (re.compile(r'\bAIza[0-9A-Za-z_\-]{30,}'), 'Google API key'),
    (re.compile(r'\bxox[baprs]-[A-Za-z0-9\-]{10,}'), 'Slack token'),
    (re.compile(r'\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}'), 'JWT'),
]

# 键值对形式：变量名像密钥，值像密钥
KEYED = re.compile(
    r'(?i)\b(?:api[_-]?key|apikey|secret[_-]?key|access[_-]?key|client[_-]?secret|auth[_-]?token|'
    r'password|passwd|private[_-]?key)\b\s*[:=]\s*["\']([A-Za-z0-9_\-]{16,})["\']'
)
# 高德 Web 服务 key 是 32 位十六进制，只在与 key 同现时才算命中
AMAP_KEY = re.compile(r'(?i)(?:key|jsapi|securityjscode)\D{0,12}["\']?([0-9a-f]{32})\b')
BARE_KEY_FILE = re.compile(r'(?i)(?:^\.env|\.key$|^\.\w*key$|secret)')
BARE_HEX = re.compile(r'\b[0-9a-f]{32}\b')
PLACEHOLDER = re.compile(r'(?i)^(?:your|my|test|demo|fake|dummy|placeholder|example|xxx+|\*+|0{8,})')


def repo_files(include_ignored: bool) -> list[Path]:
    if include_ignored:
        candidates = [p for p in REPO.rglob('*') if p.is_file()]
    else:
        # 路径用 -z 分隔且按 UTF-8 解码：默认的 text=True 会按本机 locale（Windows 常为 GBK）解码，
        # 遇到中文文件名直接抛 UnicodeDecodeError，stdout 变 None；带引号转义的路径也解析不出文件。
        result = subprocess.run(['git', 'ls-files', '-co', '--exclude-standard', '-z'], cwd=REPO,
                                capture_output=True, text=True, encoding='utf-8', errors='replace')
        if result.returncode != 0:
            raise SystemExit(f'git ls-files 失败（{result.returncode}）：{result.stderr.strip()}')
        candidates = [REPO / line for line in result.stdout.split('\0') if line.strip()]
    return [p for p in candidates
            if p.is_file()
            and p.suffix.lower() not in BINARY_SUFFIXES
            and not (SKIP_DIRS & set(p.relative_to(REPO).parts))]


def scan_file(path: Path) -> list[tuple[int, str, str]]:
    try:
        text = path.read_text(encoding='utf-8', errors='replace')
    except OSError:
        return []
    hits: list[tuple[int, str, str]] = []
    for lineno, line in enumerate(text.splitlines(), 1):
        for pattern, label in HIGH:
            if pattern.search(line):
                hits.append((lineno, label, line.strip()[:140]))
                break
        else:
            for match in KEYED.finditer(line):
                value = match.group(1)
                if not PLACEHOLDER.match(value) and not value.startswith(('os.', 'environ')):
                    hits.append((lineno, '键值对里的长随机串', line.strip()[:140]))
                    break
            else:
                match = AMAP_KEY.search(line)
                if match and not PLACEHOLDER.match(match.group(1)):
                    hits.append((lineno, '疑似高德 32 位 key', line.strip()[:140]))
                elif BARE_KEY_FILE.search(path.name) and BARE_HEX.search(line):
                    hits.append((lineno, '密钥文件里的裸 32 位 hex', line.strip()[:140]))
    return hits


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='密钥扫描（不含业务数据）')
    parser.add_argument('--all', action='store_true', help='连被 gitignore 的文件也扫')
    args = parser.parse_args(argv)

    files = repo_files(args.all)
    total = 0
    for path in files:
        hits = scan_file(path)
        if not hits:
            continue
        total += len(hits)
        rel = path.relative_to(REPO)
        for lineno, label, line in hits:
            print(f'{rel}:{lineno}: [{label}] {line}')
    print(f'\n扫描 {len(files)} 个文件，命中 {total} 处。')
    return 1 if total else 0


if __name__ == '__main__':
    sys.exit(main())
