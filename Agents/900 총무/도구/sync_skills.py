#!/usr/bin/env python3
"""방주 기본 스킬을 Claude Code용 사본에 동기화해요."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
SOURCE = REPO_ROOT / ".agents" / "skills"
DESTINATION = REPO_ROOT / ".claude" / "skills"


def skill_files(root: Path) -> dict[Path, Path]:
    return {
        path.relative_to(root): path
        for path in root.rglob("*")
        if path.is_file()
    }


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    source = skill_files(SOURCE)
    if not any(path.name == "SKILL.md" for path in source):
        print("원본 스킬을 찾을 수 없어요. .agents/skills를 확인해 주세요.")
        return 1

    destination = skill_files(DESTINATION)
    copied = 0
    for relative, origin in sorted(source.items()):
        target = DESTINATION / relative
        if relative in destination and origin.read_bytes() == target.read_bytes():
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(origin, target)
        copied += 1

    print(f"Claude Code 스킬 사본 파일 {copied}개를 갱신했어요.")
    extra = destination.keys() - source.keys()
    if extra:
        print("사본에만 있는 파일은 확인 후 정리해 주세요.")
        for relative in sorted(extra):
            print(f"- {relative.as_posix()}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
