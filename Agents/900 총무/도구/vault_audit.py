#!/usr/bin/env python3
"""달생의 방주 — 옵시디언 볼트 건강 점검 도구 (Python 3 표준 라이브러리 전용).

점검 항목:
1. 깨진 [[위키링크]] (별칭 [[노트|표시]], 헤딩 [[노트#제목]], 코드 블록/인라인 코드 제외)
2. 폴더 간 중복 노트 파일명 (README.md 제외)
3. 비-README 콘텐츠 노트의 YAML 프론트매터 누락
4. 내용이 비어 있는 .md 파일

종료 코드:
- 0: 치명적 오류(깨진 링크, 중복 파일명, 빈 파일)가 0건일 때
- 1: 치명적 오류가 1건 이상이거나 볼트 경로가 없을 때
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from collections import defaultdict
from pathlib import Path
from typing import Any

# Windows 콘솔에서도 한글 출력이 깨지지 않도록 UTF-8로 재설정해요.
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

IGNORED_DIRS = {".obsidian", ".trash", ".git", "node_modules", "__pycache__"}
FRONTMATTER_RE = re.compile(r"\A---\r?\n(.*?)\r?\n---(?:\r?\n|\Z)", re.DOTALL)
FENCED_CODE_RE = re.compile(r"(^|\n)([ \t]*)(`{3,}|~{3,})[^\n]*\n.*?\n\2\3[ \t]*(?=\n|\Z)", re.DOTALL)
INLINE_CODE_RE = re.compile(r"`[^`\n]+`")
OBSIDIAN_COMMENT_RE = re.compile(r"%%.*?%%", re.DOTALL)
HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
WIKILINK_RE = re.compile(r"(!)?\[\[([^\[\]\n]+?)\]\]")

NON_NOTE_EXTENSIONS = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".bmp",
    ".pdf", ".mp3", ".wav", ".m4a", ".ogg", ".mp4", ".mov", ".webm",
    ".csv", ".xlsx", ".pptx", ".docx", ".zip", ".canvas",
}


def nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def default_vault_path() -> Path:
    repo_root = Path(__file__).resolve().parents[3]
    return repo_root / "Obsidian"


def is_ignored(rel_path: Path) -> bool:
    for part in rel_path.parts[:-1]:
        if part in IGNORED_DIRS or part.startswith("."):
            return True
    return False


def parse_frontmatter(text: str) -> tuple[bool, list[str]]:
    """YAML 프론트매터 존재 여부와 aliases 목록을 표준 라이브러리로 파싱해요."""
    match = FRONTMATTER_RE.match(text)
    if not match:
        return False, []

    block = match.group(1)
    has_key_value = False
    aliases: list[str] = []
    in_aliases_list = False

    for raw_line in block.splitlines():
        line = raw_line.rstrip()
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue

        if in_aliases_list:
            if re.match(r"^[ \t]+-\s+", line):
                val = re.sub(r"^[ \t]+-\s+", "", line).strip().strip("'\"")
                if val:
                    aliases.append(nfc(val))
                continue
            in_aliases_list = False

        key_match = re.match(r"^([A-Za-z0-9_-]+)\s*:(.*)$", line)
        if key_match:
            has_key_value = True
            key = key_match.group(1).strip().lower()
            rest = key_match.group(2).strip()
            if key in {"alias", "aliases"}:
                if not rest:
                    in_aliases_list = True
                elif rest.startswith("[") and rest.endswith("]"):
                    inner = rest[1:-1]
                    for item in inner.split(","):
                        cleaned = item.strip().strip("'\"")
                        if cleaned:
                            aliases.append(nfc(cleaned))
                else:
                    cleaned = rest.strip("'\"")
                    if cleaned:
                        aliases.append(nfc(cleaned))

    return has_key_value, aliases


def strip_non_link_regions(text: str) -> str:
    """코드 블록, 인라인 코드, 주석을 공백으로 치환해 줄 번호를 유지해요."""

    def keep_newlines(match: re.Match[str]) -> str:
        return "\n" * match.group(0).count("\n")

    cleaned = FENCED_CODE_RE.sub(keep_newlines, text)
    cleaned = OBSIDIAN_COMMENT_RE.sub(keep_newlines, cleaned)
    cleaned = HTML_COMMENT_RE.sub(keep_newlines, cleaned)
    cleaned = INLINE_CODE_RE.sub(lambda m: " " * len(m.group(0)), cleaned)
    return cleaned


def extract_wikilinks(text: str) -> list[dict[str, Any]]:
    """본문에서 실제 위키링크 목록과 줄 번호를 추출해요."""
    sanitized = strip_non_link_regions(text)
    links: list[dict[str, Any]] = []

    for line_no, line in enumerate(sanitized.splitlines(), start=1):
        for match in WIKILINK_RE.finditer(line):
            is_embed = bool(match.group(1))
            raw_inner = match.group(2).strip()
            if not raw_inner:
                continue

            # 별칭 제거: [[대상|표시명]]
            target_part = raw_inner.split("|", 1)[0].strip()
            # 헤딩/블록 앵커 제거: [[대상#헤딩]], [[#같은문서헤딩]]
            if target_part.startswith("#"):
                continue
            note_target = target_part.split("#", 1)[0].strip()
            if not note_target:
                continue

            links.append(
                {
                    "line": line_no,
                    "raw": match.group(0),
                    "target": nfc(note_target),
                    "is_embed": is_embed,
                }
            )
    return links


def audit_vault(vault_path: Path) -> dict[str, Any]:
    md_files: list[Path] = []
    all_files_by_name: dict[str, list[str]] = defaultdict(list)
    all_files_by_rel: set[str] = set()

    for path in sorted(vault_path.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(vault_path)
        if is_ignored(rel):
            continue
        rel_posix = nfc(rel.as_posix())
        all_files_by_rel.add(rel_posix.lower())
        all_files_by_name[nfc(path.name).lower()].append(rel_posix)
        if path.suffix.lower() == ".md":
            md_files.append(path)

    stem_map: dict[str, list[str]] = defaultdict(list)
    rel_no_ext_set: set[str] = set()
    alias_set: set[str] = set()

    empty_files: list[str] = []
    missing_frontmatter: list[str] = []
    file_contents: dict[Path, str] = {}

    for md_path in md_files:
        rel_posix = nfc(md_path.relative_to(vault_path).as_posix())
        stem = nfc(md_path.stem)
        stem_key = stem.lower()
        rel_no_ext = nfc(md_path.relative_to(vault_path).with_suffix("").as_posix()).lower()

        rel_no_ext_set.add(rel_no_ext)
        if md_path.name.lower() != "readme.md":
            stem_map[stem_key].append(rel_posix)
        else:
            # README 링크도 상대 경로로 연결할 수 있도록 허용해요.
            pass

        text = md_path.read_text(encoding="utf-8-sig")
        file_contents[md_path] = text

        if not text.strip():
            empty_files.append(rel_posix)
            continue

        has_fm, aliases = parse_frontmatter(text)
        for alias in aliases:
            alias_set.add(alias.lower())

        if md_path.name.lower() != "readme.md" and not has_fm:
            missing_frontmatter.append(rel_posix)

    duplicate_names = [
        {"name": Path(paths[0]).stem, "files": sorted(paths)}
        for paths in stem_map.values()
        if len(paths) > 1
    ]
    duplicate_names.sort(key=lambda item: item["name"])

    broken_links: list[dict[str, Any]] = []
    total_links = 0

    for md_path in md_files:
        rel_posix = nfc(md_path.relative_to(vault_path).as_posix())
        text = file_contents[md_path]
        links = extract_wikilinks(text)
        total_links += len(links)

        for link in links:
            target = link["target"].replace("\\", "/").lstrip("/")
            target_lower = target.lower()
            suffix = Path(target).suffix.lower()

            resolved = False
            if suffix in NON_NOTE_EXTENSIONS:
                if target_lower in all_files_by_rel or Path(target).name.lower() in all_files_by_name:
                    resolved = True
            else:
                if target_lower.endswith(".md"):
                    target_no_ext = target_lower[:-3]
                else:
                    target_no_ext = target_lower

                if (
                    target_no_ext in stem_map
                    or target_no_ext in rel_no_ext_set
                    or target_no_ext in alias_set
                    or (target_no_ext + ".md") in all_files_by_rel
                ):
                    resolved = True

            if not resolved:
                broken_links.append(
                    {
                        "file": rel_posix,
                        "line": link["line"],
                        "raw": link["raw"],
                        "target": link["target"],
                    }
                )

    critical_count = len(broken_links) + len(duplicate_names) + len(empty_files)
    return {
        "vault": str(vault_path),
        "total_markdown_files": len(md_files),
        "total_wikilinks": total_links,
        "broken_links": broken_links,
        "duplicate_names": duplicate_names,
        "missing_frontmatter": sorted(missing_frontmatter),
        "empty_files": sorted(empty_files),
        "critical_issues": critical_count,
        "ok": critical_count == 0,
    }


def print_korean_report(report: dict[str, Any]) -> None:
    print("=== 옵시디언 볼트 건강 점검 결과 ===")
    print(f"- 대상 볼트: {report['vault']}")
    print(f"- 검사한 노트 수: {report['total_markdown_files']}개 (위키링크 {report['total_wikilinks']}개)")
    print()
    print(f"1. 깨진 [[위키링크]] : {len(report['broken_links'])}건")
    for item in report["broken_links"]:
        print(f"   - {item['file']}:{item['line']} -> {item['raw']} (대상 없음: {item['target']})")

    print(f"2. 중복 노트 파일명  : {len(report['duplicate_names'])}건")
    for item in report["duplicate_names"]:
        files_joined = ", ".join(item["files"])
        print(f"   - '{item['name']}': {files_joined}")

    print(f"3. YAML 프론트매터 누락 (경고): {len(report['missing_frontmatter'])}건")
    for rel in report["missing_frontmatter"]:
        print(f"   - {rel}")

    print(f"4. 빈 마크다운 파일  : {len(report['empty_files'])}건")
    for rel in report["empty_files"]:
        print(f"   - {rel}")

    print()
    if report["ok"]:
        if report["missing_frontmatter"]:
            print("결과: 통과 (치명적 오류 0건, 프론트매터 경고만 확인해 보세요.)")
        else:
            print("결과: 통과! 볼트가 아주 건강해요. (오류 0건)")
    else:
        print(f"결과: 점검 필요 (치명적 오류 {report['critical_issues']}건)")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="달생의 방주 옵시디언 볼트 점검 도구")
    parser.add_argument(
        "--vault",
        type=Path,
        default=default_vault_path(),
        help="점검할 옵시디언 볼트 폴더 경로 (기본값: 저장소 루트의 Obsidian/)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="결과를 JSON 형식으로 출력",
    )
    args = parser.parse_args(argv)

    vault_path = args.vault.resolve()
    if not vault_path.exists() or not vault_path.is_dir():
        msg = f"볼트 폴더를 찾을 수 없어요: {vault_path}"
        if args.json:
            print(json.dumps({"ok": False, "error": msg}, ensure_ascii=False, indent=2))
        else:
            print(f"[오류] {msg}", file=sys.stderr)
        return 1

    report = audit_vault(vault_path)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print_korean_report(report)

    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
