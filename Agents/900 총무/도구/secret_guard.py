#!/usr/bin/env python3
"""달생의 방주 — Antigravity PreToolUse 민감정보 가드 & CLI 수동 스캐너 (Python 3 표준 라이브러리 전용).

두 가지 모드로 동작해요:
1. 훅 모드 (인자 없이 실행, `.agents/hooks.json` 자동 호출):
   write_file / edit_file 호출 직전에 저장될 텍스트에 API 키·주민등록번호·휴대폰 번호·비밀번호 등
   민감정보 패턴이 들어 있는지 검사해 Antigravity protojson 형식으로 응답해요.
   - 감지됨: {"decision": "ask", "reason": "..."}
   - 안전함(또는 파싱 불가 시 fail-open): {"decision": "allow"}

2. 수동 스캔 모드 (`--scan <경로>`):
   지정한 파일 또는 폴더 아래의 텍스트 파일을 일괄 검사하고 한국어 요약을 출력해요.
   - 이상 없음: 종료 코드 0
   - 민감정보 감지 또는 경로 오류: 종료 코드 1
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

if hasattr(sys.stdin, "reconfigure"):
    sys.stdin.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# 문서 예시·플레이스홀더 오탐 방지 키워드 (소문자 비교)
PLACEHOLDER_HINTS = (
    "example",
    "placeholder",
    "your_api_key",
    "your-api-key",
    "your_token",
    "your-token",
    "your_password",
    "your-password",
    "dummy",
    "sample",
    "xxxx",
    "redacted",
    "replace_me",
    "changeme",
    "change_me",
    "<api_key>",
    "예시",
)

PLACEHOLDER_PHONES = {
    "010-0000-0000",
    "010-1234-5678",
    "010-1111-1111",
    "010-9999-9999",
}

PLACEHOLDER_PASSWORD_VALUES = {
    "password",
    "passwd",
    "your_password",
    "your-password",
    "yourpassword",
    "placeholder",
    "example",
    "changeme",
    "change_me",
    "비밀번호",
    "비밀번호입력",
}

# 패턴 우선순위: 구체적인 접두어(Anthropic)를 일반 접두어(OpenAI)보다 먼저 검사해요.
SECRET_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("Anthropic API 키", re.compile(r"(?<![A-Za-z0-9_-])sk-ant-(?:api\d+-)?[A-Za-z0-9_-]{20,}")),
    ("OpenAI API 키", re.compile(r"(?<![A-Za-z0-9_-])sk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{20,}")),
    ("Google API 키", re.compile(r"(?<![A-Za-z0-9_-])AIza[0-9A-Za-z_-]{35}(?![A-Za-z0-9_-])")),
    (
        "GitHub 액세스 토큰",
        re.compile(r"(?<![A-Za-z0-9_-])(?:ghp_[A-Za-z0-9]{36}|github_pat_[A-Za-z0-9_]{22,})(?![A-Za-z0-9_-])"),
    ),
    ("AWS 액세스 키", re.compile(r"(?<![A-Za-z0-9])AKIA[0-9A-Z]{16}(?![A-Za-z0-9])")),
    (
        "주민등록번호",
        re.compile(r"(?<!\d)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])-[1-4]\d{6}(?!\d)"),
    ),
    (
        "휴대폰 번호",
        re.compile(r"(?<!\d)010-\d{4}-\d{4}(?!\d)"),
    ),
    (
        "비밀번호",
        re.compile(r'(?i)\b(?:password|passwd|비밀번호)\s*[:=]\s*["\']?([^\s"\']{6,})["\']?'),
    ),
]

SCAN_EXTENSIONS = {".md", ".txt", ".py", ".json", ".js", ".gs", ".yaml", ".yml", ".env"}
SCAN_SKIP_DIRS = {".git", "__pycache__"}
SCAN_SKIP_FILES = {"secret_guard.py", "test_harness.py"}


def emit(payload: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def extract_target_path(args: dict[str, Any]) -> str:
    for key in ("Path", "path", "TargetFile", "file_path", "filePath"):
        value = args.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def extract_candidate_texts(args: dict[str, Any]) -> list[str]:
    texts: list[str] = []
    for key in ("Content", "content", "Replacement", "replacement", "new_str", "newText"):
        value = args.get(key)
        if isinstance(value, str) and value:
            texts.append(value)

    for edits_key in ("Edits", "edits"):
        edits = args.get(edits_key)
        if isinstance(edits, list):
            for item in edits:
                if not isinstance(item, dict):
                    continue
                for rep_key in ("Replacement", "replacement", "new_str", "newText"):
                    val = item.get(rep_key)
                    if isinstance(val, str) and val:
                        texts.append(val)
    return texts


def is_placeholder_match(kind: str, match: re.Match[str], line: str) -> bool:
    token = match.group(0)
    lowered_line = line.lower()
    lowered_token = token.lower()
    for hint in PLACEHOLDER_HINTS:
        if hint in lowered_token or hint in lowered_line:
            return True

    if kind == "휴대폰 번호":
        if token in PLACEHOLDER_PHONES:
            return True
        # 010-0000-0000, 010-2222-2222처럼 뒷자리 8개가 모두 같은 숫자면 예시로 간주해요.
        tail_digits = token[4:].replace("-", "")
        if len(set(tail_digits)) <= 1:
            return True
        return False

    if kind == "비밀번호":
        raw_val = match.group(1) if match.lastindex else ""
        cleaned_val = raw_val.strip().strip("\"'`")
        lowered_val = cleaned_val.lower()
        if not cleaned_val or lowered_val in PLACEHOLDER_PASSWORD_VALUES:
            return True
        # <...>, {...}, [...], $ENV_VAR, **** 같은 마스킹·템플릿 표기는 제외해요.
        if (
            (cleaned_val.startswith("<") and cleaned_val.endswith(">"))
            or (cleaned_val.startswith("{") and cleaned_val.endswith("}"))
            or (cleaned_val.startswith("[") and cleaned_val.endswith("]"))
            or cleaned_val.startswith("$")
            or "****" in cleaned_val
            or set(cleaned_val) <= {"*", "x", "X", "•", "●", "○", "#", "-"}
        ):
            return True
        alnum_val = re.sub(r"[^A-Za-z0-9가-힣]", "", cleaned_val)
        if not alnum_val or len(set(alnum_val)) <= 2:
            return True
        return False

    # 같은 글자가 반복된 가짜 문자열(예: sk-aaaaaaaaaaaaaaaaaaaaaa)은 제외해요.
    body = re.sub(r"^(?:sk-ant-|sk-proj-|sk-svcacct-|sk-|AIza|ghp_|github_pat_|AKIA)", "", token)
    alnum_body = re.sub(r"[^A-Za-z0-9]", "", body)
    if alnum_body and len(set(alnum_body)) <= 3:
        return True

    return False


def find_secrets_in_text(text: str) -> list[tuple[int, str]]:
    """텍스트에서 감지된 (줄 번호, 민감정보 종류) 목록을 반환해요."""
    findings: list[tuple[int, str]] = []
    for line_no, line in enumerate(text.splitlines(), start=1):
        for kind, pattern in SECRET_PATTERNS:
            for match in pattern.finditer(line):
                if not is_placeholder_match(kind, match, line):
                    findings.append((line_no, kind))
                    break
    return findings


def scan_texts(texts: list[str]) -> str | None:
    for text in texts:
        findings = find_secrets_in_text(text)
        if findings:
            return findings[0][1]
    return None


def should_scan_file(path: Path, base_dir: Path) -> bool:
    try:
        rel = path.relative_to(base_dir)
    except ValueError:
        rel = Path(path.name)

    if any(part in SCAN_SKIP_DIRS for part in rel.parts[:-1]):
        return False
    if path.name.lower() in SCAN_SKIP_FILES:
        return False
    if path.name.lower() == ".env" or path.name.lower().startswith(".env."):
        return True
    return path.suffix.lower() in SCAN_EXTENSIONS


def run_cli_scan(target: Path) -> int:
    resolved = target.resolve()
    if not resolved.exists():
        print(f"[오류] 검사 대상 경로를 찾을 수 없어요: {resolved}", file=sys.stderr)
        return 1

    files_to_scan: list[Path] = []
    base_dir = resolved if resolved.is_dir() else resolved.parent

    if resolved.is_file():
        if resolved.name.lower() not in SCAN_SKIP_FILES:
            files_to_scan.append(resolved)
    else:
        for path in sorted(resolved.rglob("*")):
            if path.is_file() and should_scan_file(path, resolved):
                files_to_scan.append(path)

    findings: list[tuple[str, int, str]] = []
    scanned_count = 0

    for file_path in files_to_scan:
        try:
            content = file_path.read_text(encoding="utf-8-sig")
        except (UnicodeDecodeError, OSError):
            continue
        scanned_count += 1
        rel_label = file_path.relative_to(base_dir).as_posix()
        for line_no, kind in find_secrets_in_text(content):
            findings.append((rel_label, line_no, kind))

    print("=== 달생의 방주 민감정보 수동 점검 결과 ===")
    print(f"- 검사 대상: {resolved}")
    print(f"- 검사한 파일: {scanned_count}개")
    print(f"- 감지된 항목: {len(findings)}건")

    if findings:
        for rel_label, line_no, kind in findings:
            print(f"  - {rel_label}:{line_no} — {kind}")
        print()
        print(
            f"결과: 점검 필요! 민감정보 패턴 {len(findings)}건이 감지됐어요. "
            "공개하거나 커밋하기 전에 제거하거나 환경 변수(.env)로 분리해 주세요."
        )
        return 1

    print()
    print("결과: 통과! 민감정보 패턴이 발견되지 않았어요.")
    return 0


def run_hook_mode() -> int:
    try:
        raw_stdin = sys.stdin.read()
        if not raw_stdin or not raw_stdin.strip():
            emit({"decision": "allow"})
            return 0

        data = json.loads(raw_stdin)
        if not isinstance(data, dict):
            emit({"decision": "allow"})
            return 0

        tool_call = data.get("toolCall") or data.get("tool_call") or data
        if not isinstance(tool_call, dict):
            emit({"decision": "allow"})
            return 0

        args = tool_call.get("args") or tool_call.get("tool_input") or tool_call.get("arguments") or {}
        if not isinstance(args, dict):
            emit({"decision": "allow"})
            return 0

        # 검사기 자체 파일을 수정할 때는 패턴 정의 문자열 때문에 오탐이 나지 않도록 건너뛰어요.
        target_path = extract_target_path(args)
        if target_path and Path(os.path.normpath(target_path)).name.lower() == "secret_guard.py":
            emit({"decision": "allow"})
            return 0

        texts = extract_candidate_texts(args)
        if not texts:
            emit({"decision": "allow"})
            return 0

        detected_kind = scan_texts(texts)
        if detected_kind:
            emit(
                {
                    "decision": "ask",
                    "reason": f"민감 정보(API 키 또는 개인정보) 패턴이 감지됐어요: {detected_kind}. 저장하기 전에 꼭 확인해 주세요.",
                }
            )
            return 0

        emit({"decision": "allow"})
        return 0
    except Exception:
        # 잘못된 JSON이나 예상치 못한 입력에서는 작업을 막지 않고 안전하게 통과해요.
        emit({"decision": "allow"})
        return 0


def parse_cli_args(argv: list[str]) -> argparse.Namespace | None:
    if not argv:
        return None
    if not any(arg in ("--scan", "-h", "--help") or arg.startswith("--scan=") for arg in argv):
        return None

    parser = argparse.ArgumentParser(
        description="달생의 방주 민감정보 가드 (기본: Antigravity PreToolUse 훅 / --scan: 폴더·파일 수동 검사)"
    )
    parser.add_argument(
        "--scan",
        type=Path,
        metavar="PATH",
        help="민감정보 패턴을 일괄 검사할 파일 또는 폴더 경로 (예: --scan .)",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    raw_argv = sys.argv[1:] if argv is None else argv
    cli_args = parse_cli_args(raw_argv)
    if cli_args is not None and cli_args.scan is not None:
        return run_cli_scan(cli_args.scan)
    return run_hook_mode()


if __name__ == "__main__":
    raise SystemExit(main())
