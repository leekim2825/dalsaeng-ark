#!/usr/bin/env python3
"""달생의 방주 — 하네스 종합 자가 검증 스크립트 (Python 3 표준 라이브러리 전용).

검증 항목 (12개)
1. 루트 AGENTS.md 존재 및 크기 (< 24,000 바이트)
2. 12개 기본 스킬의 존재, YAML 프론트매터, kebab-case 폴더명 일치, 비어 있지 않은 description
3. Antigravity와 Claude Code의 PreToolUse 스키마·스크립트 경로 검증
4. secret_guard.py의 훅 동작(API 키·주민번호·휴대폰·비밀번호·예시 허용·fail-open) 및 `--scan` CLI 모드 검증
5. vault_audit.py 실행 결과 (종료 코드 0, 깨진 링크 0, 중복 파일명 0, 빈 파일 0)
6. 저장소 전체 `*.md` 문서의 상대 마크다운 링크 실재 여부 검증
7. extras/gemini-app-bridge/ 파일 존재 및 핵심 안전 패턴(줄 고정 정규식, 줄바꿈 정규화, 실패 블록 보존 등) 검증
8. 공개 저장소 안전성 점검 (개인 OS 사용자 경로, 실제 이메일, 전화번호·주민번호, API 키 유출 0건)
9. Git 및 ZIP 설치 안내서 검증
10. Claude Code 스킬 사본의 파일 목록·내용 일치
11. CLAUDE.md에서 AGENTS.md를 불러오는 연결 확인
12. 대표실과 기본 팀·확장 구역 STATE.md의 최상위 칸 검증
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import unquote

# `python -I`처럼 스크립트 폴더가 import 경로에서 빠지는 실행에서도 같은 폴더의 도구를 찾게 해요.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from sync_skills import skill_files  # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

REPO_ROOT = Path(__file__).resolve().parents[3]
TOOLS_DIR = Path(__file__).resolve().parent

EXPECTED_SKILLS = [
    "onboarding",
    "lecture-review",
    "concept-wiki",
    "textbook-study",
    "exam-prep",
    "presentation-deck",
    "contest-scout",
    "experience-card",
    "campus-admin",
    "weekly-review",
    "vault-audit",
    "team-architect",
]

KEBAB_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
FRONTMATTER_RE = re.compile(r"\A---\r?\n(.*?)\r?\n---(?:\r?\n|\Z)", re.DOTALL)
FENCED_CODE_RE = re.compile(r"(^|\n)([ \t]*)(`{3,}|~{3,})[^\n]*\n.*?\n\2\3[ \t]*(?=\n|\Z)", re.DOTALL)
INLINE_CODE_RE = re.compile(r"`[^`\n]+`")
MD_LINK_RE = re.compile(r"(?<!!)\[[^\]]*\]\((?:<([^>\n]+)>|([^)\s]+)(?:\s+\"[^\"]*\")?)\)")

TEXT_EXTENSIONS = {".md", ".txt", ".json", ".py", ".gs", ".yml", ".yaml", ".gitignore"}
SKIP_DIRS = {".git", "__pycache__", "node_modules", ".trash"}
SCANNER_SELF_FILES = {"secret_guard.py", "test_harness.py"}
LOCAL_SETTINGS = ".dalsaeng.local.json"

ALLOWED_EMAIL_DOMAINS = (
    "example.com",
    "example.org",
    "example.net",
    "users.noreply.github.com",
)
PLACEHOLDER_HINTS = (
    "example",
    "placeholder",
    "your_api_key",
    "your-api-key",
    "your_token",
    "your-token",
    "dummy",
    "sample",
    "xxxx",
    "redacted",
    "예시",
)
PLACEHOLDER_PHONES = {
    "010-0000-0000",
    "010-1234-5678",
    "010-1111-1111",
    "010-9999-9999",
}

PERSONAL_PATH_RE = re.compile(r"(?:[A-Za-z]:[\\/]+Users[\\/]+|/Users/|/home/)", re.IGNORECASE)
EMAIL_RE = re.compile(r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)\b")
KOREAN_PHONE_RE = re.compile(r"(?<!\d)010-\d{4}-\d{4}(?!\d)")
RRN_RE = re.compile(r"(?<!\d)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])-[1-4]\d{6}(?!\d)")
API_KEY_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("Anthropic API 키", re.compile(r"(?<![A-Za-z0-9_-])sk-ant-(?:api\d+-)?[A-Za-z0-9_-]{20,}")),
    ("OpenAI API 키", re.compile(r"(?<![A-Za-z0-9_-])sk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{20,}")),
    ("Google API 키", re.compile(r"(?<![A-Za-z0-9_-])AIza[0-9A-Za-z_-]{35}(?![A-Za-z0-9_-])")),
    (
        "GitHub 액세스 토큰",
        re.compile(r"(?<![A-Za-z0-9_-])(?:ghp_[A-Za-z0-9]{36}|github_pat_[A-Za-z0-9_]{22,})(?![A-Za-z0-9_-])"),
    ),
    ("AWS 액세스 키", re.compile(r"(?<![A-Za-z0-9])AKIA[0-9A-Z]{16}(?![A-Za-z0-9])")),
]


def parse_skill_frontmatter(text: str) -> dict[str, str] | None:
    """단일 줄 값과 YAML 멀티라인 블록 스칼라(>, >-, |, |-)를 지원하는 경량 파서예요."""
    match = FRONTMATTER_RE.match(text)
    if not match:
        return None

    lines = match.group(1).splitlines()
    result: dict[str, str] = {}
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            i += 1
            continue

        key_match = re.match(r"^([A-Za-z0-9_-]+)\s*:(.*)$", line)
        if not key_match:
            i += 1
            continue

        key = key_match.group(1).strip()
        raw_val = key_match.group(2).strip()

        if raw_val in {">", ">-", ">+", "|", "|-", "|+"}:
            block_lines: list[str] = []
            i += 1
            while i < len(lines):
                nxt = lines[i]
                if nxt.strip() == "":
                    block_lines.append("")
                    i += 1
                elif nxt.startswith(" ") or nxt.startswith("\t"):
                    block_lines.append(nxt.strip())
                    i += 1
                else:
                    break
            result[key] = " ".join(part for part in block_lines if part).strip()
            continue

        result[key] = raw_val.strip("'\"")
        i += 1

    return result


def check_agents_md() -> tuple[bool, str]:
    agents_md = REPO_ROOT / "AGENTS.md"
    if not agents_md.is_file():
        return False, "루트 AGENTS.md 파일이 없어요."
    size = agents_md.stat().st_size
    if size >= 24000:
        return False, f"AGENTS.md 크기가 24,000 바이트를 넘었어요 ({size:,} 바이트)."
    return True, f"AGENTS.md 확인 완료 ({size:,} 바이트 < 24,000 바이트)"


def check_skills() -> tuple[bool, str]:
    skills_root = REPO_ROOT / ".agents" / "skills"
    if not skills_root.is_dir():
        return False, ".agents/skills 폴더가 없어요."

    errors: list[str] = []
    for skill_name in EXPECTED_SKILLS:
        skill_dir = skills_root / skill_name
        skill_file = skill_dir / "SKILL.md"
        if not skill_file.is_file():
            errors.append(f"스킬 누락: {skill_name}/SKILL.md")
            continue

        if not KEBAB_RE.match(skill_name):
            errors.append(f"폴더명이 kebab-case가 아님: {skill_name}")

        text = skill_file.read_text(encoding="utf-8-sig")
        fm = parse_skill_frontmatter(text)
        if not fm:
            errors.append(f"YAML 프론트매터 누락/오류: {skill_name}/SKILL.md")
            continue

        fm_name = fm.get("name", "")
        fm_desc = fm.get("description", "")
        if fm_name != skill_name:
            errors.append(f"name 불일치 ({skill_name}): frontmatter='{fm_name}'")
        if not KEBAB_RE.match(fm_name):
            errors.append(f"frontmatter name이 kebab-case가 아님: '{fm_name}'")
        if not fm_desc:
            errors.append(f"description 비어 있음: {skill_name}/SKILL.md")

    if errors:
        return False, "; ".join(errors)
    return True, f"12개 기본 스킬 모두 유효해요 ({len(EXPECTED_SKILLS)}/12)"


def check_hooks_json() -> tuple[bool, str]:
    hooks_file = REPO_ROOT / ".agents" / "hooks.json"
    if not hooks_file.is_file():
        return False, ".agents/hooks.json 파일이 없어요."

    try:
        data = json.loads(hooks_file.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as exc:
        return False, f".agents/hooks.json 파싱 실패: {exc}"

    if not isinstance(data, dict) or not data:
        return False, ".agents/hooks.json 최상위는 훅 이름별 객체여야 해요."

    sg = data.get("secret-guard")
    if not isinstance(sg, dict):
        return False, "최상위 'secret-guard' 키가 없어요."

    pre_hooks = sg.get("PreToolUse")
    if not isinstance(pre_hooks, list) or not pre_hooks:
        return False, "'secret-guard.PreToolUse' 배열이 비어 있어요."

    first = pre_hooks[0]
    if not isinstance(first, dict) or "write_file" not in str(first.get("matcher", "")):
        return False, "PreToolUse matcher에 write_file이 포함되어야 해요."

    cmd_hooks = first.get("hooks")
    if not isinstance(cmd_hooks, list) or not cmd_hooks:
        return False, "PreToolUse[0].hooks 배열이 비어 있어요."

    hook_entry = cmd_hooks[0]
    if hook_entry.get("type") != "command" or not hook_entry.get("command"):
        return False, "훅 항목의 type/command 형식이 잘못되었어요."

    # hooks.json의 작업 디렉터리(.agents/) 기준으로 스크립트 경로 실재 확인
    cmd_str = str(hook_entry["command"])
    path_match = re.search(r'"([^"]+\.py)"', cmd_str)
    if not path_match:
        return False, f"훅 command에서 파이썬 스크립트 경로를 찾지 못했어요: {cmd_str}"

    resolved_script = (hooks_file.parent / path_match.group(1)).resolve()
    if not resolved_script.is_file():
        return False, f"훅이 가리키는 스크립트가 없어요: {resolved_script}"

    settings_file = REPO_ROOT / ".claude" / "settings.json"
    try:
        settings = json.loads(settings_file.read_text(encoding="utf-8-sig"))
        groups = settings["hooks"]["PreToolUse"]
        commands = [
            hook["command"]
            for group in groups
            if set(group.get("matcher", "").split("|")) == {"Write", "Edit"}
            for hook in group["hooks"]
            if hook["type"] == "command"
        ]
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        return False, f".claude/settings.json PreToolUse 설정 오류: {exc}"

    for command in commands:
        if not isinstance(command, str):
            continue
        match = re.search(r'"\$\{CLAUDE_PROJECT_DIR\}/([^"]+\.py)"', command)
        if match and (REPO_ROOT / match[1]).resolve() == resolved_script:
            return True, "Antigravity와 Claude Code의 PreToolUse 설정과 검사기 경로를 확인했어요."
    return False, ".claude/settings.json에 Write·Edit용 secret_guard.py 연결이 필요해요."


def run_secret_guard(payload: str) -> dict[str, Any]:
    script = TOOLS_DIR / "secret_guard.py"
    proc = subprocess.run(
        [sys.executable, str(script)],
        input=payload,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"secret_guard.py 비정상 종료({proc.returncode}): {proc.stderr}")
    return json.loads(proc.stdout.strip())


def run_secret_guard_scan(target: Path) -> subprocess.CompletedProcess[str]:
    script = TOOLS_DIR / "secret_guard.py"
    return subprocess.run(
        [sys.executable, str(script), "--scan", str(target)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=str(REPO_ROOT),
        check=False,
    )


def check_secret_guard() -> tuple[bool, str]:
    # 테스트용 가짜 토큰은 파일 자체 오탐을 막기 위해 조각으로 조립해요.
    fake_openai = "sk-" + "proj-" + "AbCdEfGh1234567890IjKlMnOpQrSt"
    fake_anthropic = "sk-" + "ant-" + "api03-" + "ZyXwVuTs9876543210RqPoNmLkJiHg"
    fake_google = "AI" + "za" + "SyB9xK4mN2pQ7rT5vW8yZ1cF3hJ6kL0mN2p"
    fake_github = "gh" + "p_" + "9a8B7c6D5e4F3g2H1i0J9k8L7m6N5o4P3q2R"
    fake_aws = "AK" + "IA" + "IOSFODNN7REALKEY"
    fake_rrn = "980512" + "-" + "1456789"
    fake_phone = "010" + "-" + "3847" + "-" + "2915"
    fake_pw = "MyS3cr" + "et!99"

    cases: list[tuple[str, str, str]] = [
        (
            "안전 텍스트",
            json.dumps(
                {"toolCall": {"name": "write_file", "args": {"Path": "note.md", "Content": "재료역학 1주차 복습입니다."}}}
            ),
            "allow",
        ),
        (
            "문서 예시(YOUR_API_KEY)",
            json.dumps(
                {
                    "toolCall": {
                        "name": "write_file",
                        "args": {"Path": "guide.md", "Content": "YOUR_API_KEY=" + fake_openai},
                    }
                }
            ),
            "allow",
        ),
        ("잘못된 JSON(fail-open)", "{not-valid-json", "allow"),
        (
            "OpenAI 키 감지",
            json.dumps({"toolCall": {"name": "write_file", "args": {"Path": "a.txt", "Content": "KEY=" + fake_openai}}}),
            "ask",
        ),
        (
            "Anthropic 키 감지",
            json.dumps(
                {"toolCall": {"name": "edit_file", "args": {"Path": "a.txt", "Replacement": "KEY=" + fake_anthropic}}}
            ),
            "ask",
        ),
        (
            "Google API 키 감지",
            json.dumps(
                {
                    "toolCall": {
                        "name": "edit_file",
                        "args": {"Path": "a.txt", "Edits": [{"Replacement": "API=" + fake_google}]},
                    }
                }
            ),
            "ask",
        ),
        (
            "GitHub 토큰 감지",
            json.dumps({"toolCall": {"name": "write_file", "args": {"Path": "a.txt", "Content": fake_github}}}),
            "ask",
        ),
        (
            "AWS 키 감지",
            json.dumps({"toolCall": {"name": "write_file", "args": {"Path": "a.txt", "Content": fake_aws}}}),
            "ask",
        ),
        (
            "주민등록번호 감지",
            json.dumps({"toolCall": {"name": "write_file", "args": {"Path": "a.txt", "Content": "번호: " + fake_rrn}}}),
            "ask",
        ),
        (
            "휴대폰 번호 감지",
            json.dumps({"toolCall": {"name": "write_file", "args": {"Path": "a.txt", "Content": "연락처: " + fake_phone}}}),
            "ask",
        ),
        (
            "휴대폰 예시 허용(010-1234-5678 / 010-0000-0000)",
            json.dumps(
                {
                    "toolCall": {
                        "name": "write_file",
                        "args": {"Path": "guide.md", "Content": "010-0000-0000 / 010-1234-5678 / 010-XXXX-XXXX"},
                    }
                }
            ),
            "allow",
        ),
        (
            "영문 비밀번호 할당 감지",
            json.dumps(
                {"toolCall": {"name": "write_file", "args": {"Path": "cfg.env", "Content": 'password = "' + fake_pw + '"'}}}
            ),
            "ask",
        ),
        (
            "한글 비밀번호 할당 감지",
            json.dumps(
                {"toolCall": {"name": "write_file", "args": {"Path": "memo.txt", "Content": "비밀번호: " + fake_pw}}}
            ),
            "ask",
        ),
        (
            "비밀번호 예시 허용(your_password / **** / <...>)",
            json.dumps(
                {
                    "toolCall": {
                        "name": "write_file",
                        "args": {
                            "Path": "guide.md",
                            "Content": "password = your_password\npasswd: ********\n비밀번호: <비밀번호입력>",
                        },
                    }
                }
            ),
            "allow",
        ),
    ]

    failures: list[str] = []
    for label, stdin_payload, expected_decision in cases:
        try:
            res = run_secret_guard(stdin_payload)
        except Exception as exc:
            failures.append(f"{label} 실행 오류: {exc}")
            continue
        actual = res.get("decision")
        if actual != expected_decision:
            failures.append(f"{label}: 기대={expected_decision}, 실제={actual}")
        if expected_decision == "ask" and not res.get("reason"):
            failures.append(f"{label}: ask 응답에 reason이 비어 있음")

    claude_cases = [
        ("Write", {"content": fake_openai}, "deny"),
        ("Write", {"file_path": "scratch/secret_guard.py", "content": fake_openai}, "deny"),
        ("Edit", {"old_string": "이전 메모", "new_string": fake_anthropic}, "deny"),
        ("Edit", {"old_string": fake_openai, "new_string": "정리한 메모"}, None),
    ]
    for tool_name, fields, expected in claude_cases:
        payload = json.dumps({
            "hook_event_name": "PreToolUse",
            "tool_name": tool_name,
            "tool_input": {"file_path": "note.md", **fields},
        })
        try:
            response = run_secret_guard(payload)
        except Exception as exc:
            failures.append(f"Claude Code {tool_name} 실행 오류: {exc}")
            continue
        output = response.get("hookSpecificOutput", {})
        if expected is None and response:
            failures.append(f"Claude Code {tool_name}: 안전한 수정의 기본 권한 흐름을 바꿨어요.")
        if expected == "deny" and (
            output.get("permissionDecision") != expected
            or output.get("hookEventName") != "PreToolUse"
            or not output.get("permissionDecisionReason")
        ):
            failures.append(f"Claude Code {tool_name}: 차단 응답이 올바르지 않아요.")

    # CLI `--scan .` 모드 검증: 현재 저장소 통과(0) + 임시 오염 폴더 감지(1)
    repo_scan = run_secret_guard_scan(Path("."))
    if repo_scan.returncode != 0:
        failures.append(f"CLI --scan . 실패(종료 코드 {repo_scan.returncode}): {repo_scan.stdout.strip()}")

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir)
        (tmp_path / "clean.md").write_text("안전한 일반 공부 노트예요.\n", encoding="utf-8")
        clean_scan = run_secret_guard_scan(tmp_path)
        if clean_scan.returncode != 0:
            failures.append(f"CLI --scan 정상 폴더 오탐(종료 코드 {clean_scan.returncode})")

        (tmp_path / "leaked.txt").write_text(
            f"연락처: {fake_phone}\npassword={fake_pw}\n",
            encoding="utf-8",
        )
        dirty_scan = run_secret_guard_scan(tmp_path)
        if dirty_scan.returncode != 1:
            failures.append(f"CLI --scan 민감정보 미감지(기대=1, 실제={dirty_scan.returncode})")

    if failures:
        return False, "; ".join(failures)
    return True, f"secret_guard.py 훅 시나리오 {len(cases) + len(claude_cases)}개 + CLI --scan 검증 통과"


def check_vault_audit() -> tuple[bool, str]:
    script = TOOLS_DIR / "vault_audit.py"
    proc = subprocess.run(
        [sys.executable, str(script), "--json"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if proc.returncode != 0:
        return False, f"vault_audit.py 종료 코드 {proc.returncode}: {proc.stdout or proc.stderr}"

    try:
        report = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        return False, f"vault_audit.py JSON 파싱 실패: {exc}"

    broken = len(report.get("broken_links", []))
    dups = len(report.get("duplicate_names", []))
    empty = len(report.get("empty_files", []))
    if broken or dups or empty:
        return False, f"볼트 오류 발견 (깨진 링크 {broken}, 중복 {dups}, 빈 파일 {empty})"

    return (
        True,
        f"Obsidian 볼트 정상 (노트 {report.get('total_markdown_files')}개, 링크 {report.get('total_wikilinks')}개, 오류 0건)",
    )


def check_relative_markdown_links() -> tuple[bool, str]:
    required_docs = [
        REPO_ROOT / "README.md",
        REPO_ROOT / "AGENTS.md",
        REPO_ROOT / "Agents" / "000 대표실" / "조직표.md",
    ]
    missing_docs = [
        doc.relative_to(REPO_ROOT).as_posix()
        for doc in required_docs
        if not doc.is_file()
    ]

    md_docs: list[Path] = []
    for doc in sorted(REPO_ROOT.rglob("*.md")):
        if not doc.is_file():
            continue
        rel = doc.relative_to(REPO_ROOT)
        if any(part in SKIP_DIRS or part == ".obsidian" for part in rel.parts[:-1]):
            continue
        md_docs.append(doc)

    broken: list[str] = []
    checked_count = 0

    for doc in md_docs:
        text = doc.read_text(encoding="utf-8-sig")
        sanitized = FENCED_CODE_RE.sub("", text)
        sanitized = INLINE_CODE_RE.sub("", sanitized)

        for match in MD_LINK_RE.finditer(sanitized):
            raw_href = (match.group(1) or match.group(2) or "").strip()
            if not raw_href or raw_href.startswith(("#", "http://", "https://", "mailto:", "tel:")):
                continue

            href_no_anchor = raw_href.split("#", 1)[0].split("?", 1)[0].strip()
            if not href_no_anchor:
                continue

            decoded = unquote(href_no_anchor)
            resolved = (doc.parent / decoded).resolve()
            checked_count += 1
            if not resolved.exists():
                broken.append(f"{doc.relative_to(REPO_ROOT).as_posix()} -> {raw_href}")

    if missing_docs:
        return False, f"핵심 문서 누락: {', '.join(missing_docs)}"
    if broken:
        return False, f"깨진 상대 링크 {len(broken)}건: " + "; ".join(broken)
    return True, f"전체 마크다운 문서 {len(md_docs)}개의 상대 링크 {checked_count}건 모두 실재 확인"


def check_gemini_bridge() -> tuple[bool, str]:
    bridge_dir = REPO_ROOT / "extras" / "gemini-app-bridge"
    code_gs = bridge_dir / "Code.gs"
    skill_md = bridge_dir / "dalsaeng-vault-bridge" / "SKILL.md"
    starter_txt = bridge_dir / "동기화함_초기문구.txt"

    errors: list[str] = []
    if not code_gs.is_file():
        errors.append("Code.gs 없음")
    else:
        gs_text = code_gs.read_text(encoding="utf-8-sig")
        if not re.search(r"/\^[^\n]*VAULT_WRITE[^\n]*END_WRITE[^\n]*\$/gm", gs_text):
            errors.append("Code.gs에 줄 고정(^...$) VAULT_WRITE 정규식이 없음")
        if not re.search(r"\\r\\n\|\\r\|\\v", gs_text):
            errors.append("Code.gs에 줄바꿈 정규화(\\r\\n|\\r|\\v)가 없음")
        for token in ("CREATE_OR_REPLACE", "APPEND", "setContent", ".."):
            if token not in gs_text:
                errors.append(f"Code.gs 필수 요소 누락: {token}")
        # 실패 블록 보존 로직 검증: 전체 블록 무조건 삭제 금지 + 실패 블록 수집/재삽입 확인
        if re.search(r"rawText\.replace\s*\(\s*BLOCK_REGEX\s*,\s*['\"]['\"]\s*\)", gs_text):
            errors.append("Code.gs가 실패 여부와 무관하게 BLOCK_REGEX를 일괄 삭제하고 있음")
        if "failedBlocks.push(" not in gs_text or "failedBlocks.join(" not in gs_text:
            errors.append("Code.gs에 실패 블록 보존(failedBlocks) 로직이 없음")

    if not skill_md.is_file():
        errors.append("dalsaeng-vault-bridge/SKILL.md 없음")
    else:
        fm = parse_skill_frontmatter(skill_md.read_text(encoding="utf-8-sig"))
        if not fm or fm.get("name") != "dalsaeng-vault-bridge" or not fm.get("description"):
            errors.append("dalsaeng-vault-bridge/SKILL.md 프론트매터 오류")

    if not starter_txt.is_file():
        errors.append("동기화함_초기문구.txt 없음")
    else:
        starter_text = starter_txt.read_text(encoding="utf-8-sig")
        if "===VAULT_WRITE===" in starter_text or "===END_WRITE===" in starter_text:
            errors.append("동기화함_초기문구.txt에 리터럴 동기화 마커가 포함되어 있음")

    if errors:
        return False, "; ".join(errors)
    return True, "Gemini 앱 브리지(Code.gs 실패 블록 보존·정규화 · SKILL.md · 초기문구) 검증 완료"


def is_placeholder_line(line: str, token: str) -> bool:
    lowered_line = line.lower()
    lowered_token = token.lower()
    if any(hint in lowered_line or hint in lowered_token for hint in PLACEHOLDER_HINTS):
        return True
    body = re.sub(r"^(?:sk-ant-|sk-proj-|sk-svcacct-|sk-|AIza|ghp_|github_pat_|AKIA)", "", token)
    alnum_body = re.sub(r"[^A-Za-z0-9]", "", body)
    return bool(alnum_body) and len(set(alnum_body)) <= 3


def check_no_personal_leaks() -> tuple[bool, str]:
    ignore_file = REPO_ROOT / ".gitignore"
    if not ignore_file.is_file() or f"/{LOCAL_SETTINGS}" not in ignore_file.read_text(encoding="utf-8-sig").splitlines():
        return False, f".gitignore에 루트 개인 설정 {LOCAL_SETTINGS}의 제외 규칙이 필요해요."
    if (REPO_ROOT / ".git").exists() and shutil.which("git"):
        ignored = subprocess.run(
            ["git", "check-ignore", "--quiet", "--", LOCAL_SETTINGS],
            cwd=REPO_ROOT,
            capture_output=True,
            check=False,
        )
        if ignored.returncode != 0:
            return False, f"{LOCAL_SETTINGS}가 Git 검사에서 제외되지 않았어요. 추적 여부와 제외 규칙을 확인해 주세요."

    hits: list[str] = []
    scanned = 0

    for path in sorted(REPO_ROOT.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(REPO_ROOT)
        if rel == Path(LOCAL_SETTINGS):
            continue
        if any(part in SKIP_DIRS for part in rel.parts[:-1]):
            continue
        if path.name.lower() in SCANNER_SELF_FILES:
            continue
        if path.suffix.lower() not in TEXT_EXTENSIONS and path.name not in TEXT_EXTENSIONS:
            continue

        scanned += 1
        try:
            content = path.read_text(encoding="utf-8-sig")
        except UnicodeDecodeError:
            continue

        rel_posix = rel.as_posix()
        for line_no, line in enumerate(content.splitlines(), start=1):
            if PERSONAL_PATH_RE.search(line):
                hits.append(f"{rel_posix}:{line_no} (개인 OS 사용자 경로)")
                continue

            for email_match in EMAIL_RE.finditer(line):
                domain = email_match.group(1).lower()
                if not any(domain == d or domain.endswith("." + d) for d in ALLOWED_EMAIL_DOMAINS):
                    hits.append(f"{rel_posix}:{line_no} (실제 이메일 주소)")
                    break

            for phone_match in KOREAN_PHONE_RE.finditer(line):
                phone = phone_match.group(0)
                tail_digits = phone[4:].replace("-", "")
                if phone not in PLACEHOLDER_PHONES and len(set(tail_digits)) > 1 and not is_placeholder_line(line, phone):
                    hits.append(f"{rel_posix}:{line_no} (휴대폰 번호)")
                    break

            for rrn_match in RRN_RE.finditer(line):
                if not is_placeholder_line(line, rrn_match.group(0)):
                    hits.append(f"{rel_posix}:{line_no} (주민등록번호)")
                    break

            for kind, key_re in API_KEY_PATTERNS:
                for key_match in key_re.finditer(line):
                    if not is_placeholder_line(line, key_match.group(0)):
                        hits.append(f"{rel_posix}:{line_no} ({kind})")
                        break

    if hits:
        return False, f"공개 안전성 위반 {len(hits)}건: " + "; ".join(hits[:10])
    return True, f"공개 안전성 점검 통과 ({scanned}개 텍스트 파일, 개인 경로·이메일·전화번호·키 유출 0건)"


def check_install_guide() -> tuple[bool, str]:
    install_md = REPO_ROOT / "INSTALL.md"
    if not install_md.is_file():
        return False, "INSTALL.md 파일이 없어요"
    text = install_md.read_text(encoding="utf-8-sig")
    required_snippets = [
        "archive/refs/heads/main.zip",
        "Get-ChildItem",
        "-Force",
        'cp -a "$SRC_DIR/."',
        "test_harness.py",
    ]
    missing = [s for s in required_snippets if s not in text]
    if missing:
        return False, f"INSTALL.md 필수 항목 누락: {', '.join(missing)}"
    return True, "INSTALL.md 한 줄 자동 설치 절차(Git + Windows/macOS ZIP) 확인 완료"


def check_claude_skill_copies() -> tuple[bool, str]:
    source = skill_files(REPO_ROOT / ".agents" / "skills")
    copies = skill_files(REPO_ROOT / ".claude" / "skills")
    missing = source.keys() - copies.keys()
    extra = copies.keys() - source.keys()
    different = {
        path for path in source.keys() & copies.keys()
        if source[path].read_bytes() != copies[path].read_bytes()
    }
    if missing or extra or different:
        paths = ", ".join(path.as_posix() for path in sorted(missing | extra | different))
        return False, f"Claude Code 스킬 사본 불일치 ({paths}). sync_skills.py 실행 결과를 확인해 주세요."
    count = sum(path.name == "SKILL.md" for path in source)
    return True, f"스킬 {count}개, 파일 {len(source)}개가 원본과 일치해요."


def check_claude_md() -> tuple[bool, str]:
    bridge = REPO_ROOT / "CLAUDE.md"
    if not bridge.is_file() or bridge.read_text(encoding="utf-8-sig").strip() != "@AGENTS.md":
        return False, "루트 CLAUDE.md에 @AGENTS.md 연결이 필요해요."
    return True, "CLAUDE.md에서 @AGENTS.md를 불러와요."


def check_state_sections() -> tuple[bool, str]:
    agents_dir = REPO_ROOT / "Agents"
    built_in_dirs = (
        "000 대표실",
        "100 학업/110 수업복습",
        "100 학업/120 개념정독",
        "100 학업/130 시험과제",
        "100 학업/140 발표조사",
        "200 진로/210 공모전기회",
        "200 진로/220 경험자소서",
        "200 진로/230 포트폴리오",
        "300 학교생활/310 팀플소통",
        "300 학교생활/320 학사일정",
        "400 기록리뷰/410 주간리뷰",
        "500 사이드프로젝트",
    )
    expected = ["진행 중", "다음 할 일", "주의"]
    errors: list[str] = []
    for directory in built_in_dirs:
        doc = agents_dir / directory / "STATE.md"
        if not doc.is_file():
            errors.append(f"{directory}/STATE.md 파일이 없어요.")
            continue
        content = FENCED_CODE_RE.sub("", doc.read_text(encoding="utf-8-sig"))
        sections = re.findall(r"^##[ \t]+(.+?)[ \t]*$", content, flags=re.MULTILINE)
        if sections != expected:
            actual = " / ".join(sections) or "없음"
            errors.append(f"{directory}/STATE.md의 칸 순서를 확인해 주세요 ({actual}).")
    if errors:
        return False, "; ".join(errors)
    return True, f"기본 STATE.md {len(built_in_dirs)}개의 진행 중 / 다음 할 일 / 주의 순서를 확인했어요."


def main() -> int:
    checks = [
        ("1. AGENTS.md 존재 및 크기", check_agents_md),
        ("2. 12개 기본 스킬 검증", check_skills),
        ("3. Antigravity·Claude Code 훅 설정 검증", check_hooks_json),
        ("4. secret_guard.py 훅 + CLI 테스트", check_secret_guard),
        ("5. vault_audit.py 볼트 감사", check_vault_audit),
        ("6. 전체 마크다운 상대 링크 검증", check_relative_markdown_links),
        ("7. Gemini 앱 브리지 검증", check_gemini_bridge),
        ("8. 공개 안전성(개인정보·키 유출) 점검", check_no_personal_leaks),
        ("9. 한 줄 설치 안내서(INSTALL.md) 검증", check_install_guide),
        ("10. Claude Code 스킬 사본 검증", check_claude_skill_copies),
        ("11. Claude Code 공통 규칙 연결 검증", check_claude_md),
        ("12. 기본 STATE.md 3개 칸 검증", check_state_sections),
    ]

    print("=== 달생의 방주 하네스 자가 점검 ===")
    passed = 0
    failed = 0

    for title, fn in checks:
        ok, detail = fn()
        tag = "[PASS]" if ok else "[FAIL]"
        print(f"{tag} {title} — {detail}")
        if ok:
            passed += 1
        else:
            failed += 1

    print()
    print(f"요약: 통과 {passed}개 / 실패 {failed}개 (전체 {len(checks)}개)")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
