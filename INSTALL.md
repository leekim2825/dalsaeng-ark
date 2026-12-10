# 🚢 달생의 방주 (`dalsaeng-ark`) 한 줄 자동 설치 안내서

> Google Antigravity에서 한 줄 요청으로 「달생의 방주」를 설치하는 절차예요. 설치한 폴더는 Claude Code와 Codex에서도 열 수 있어요.
> 사람이 직접 읽어도 무슨 명령이 실행되는지 한눈에 확인할 수 있게 투명하게 적어 두었어요.

## 설치 대상 저장소
- GitHub 저장소: `https://github.com/leekim2825/dalsaeng-ark`
- Git 클론 주소: `https://github.com/leekim2825/dalsaeng-ark.git`
- ZIP 내려받기 주소 (Git 미설치 환경용): `https://github.com/leekim2825/dalsaeng-ark/archive/refs/heads/main.zip`

---

## 안전 원칙 (반드시 지키기)
1. **기존 사용자 파일을 절대 덮어쓰거나 지우지 않아요.**
2. 외부 스크립트를 파이프(`curl | sh`, `irm | iex`)로 실행하지 않고, 위 GitHub 저장소 파일만 내려받아 배치해요.
3. 설치 전 대상 폴더가 비어 있지 않으면 덮어쓰지 말고 새 폴더에 설치하거나 사용자에게 먼저 물어요.

---

## 에이전트 실행 순서 (1단계 → 4단계)

### 1단계 · 운영체제와 설치 위치 결정
1. 현재 운영체제(Windows / macOS / Linux)와 현재 작업 폴더(`cwd`)가 비어 있는지 확인해요.
2. 설치 대상 폴더(`DEST`)를 아래 규칙으로 정해요.
   - **현재 작업 폴더가 완전히 비어 있으면**(숨김 파일 포함 0개): `DEST` = 현재 작업 폴더(바로 여기에 설치)
   - **현재 작업 폴더에 이미 다른 파일이 있으면**:
     - Windows: `Join-Path ([Environment]::GetFolderPath('MyDocuments')) 'dalsaeng-ark'`
     - macOS / Linux: `$HOME/Documents/dalsaeng-ark`
   - 만약 해당 `DEST` 폴더가 이미 존재하고 비어 있지 않으면, 기존 파일을 건드리지 말고 `dalsaeng-ark-2` 같은 새 폴더를 쓰거나 사용자에게 먼저 확인받아요.

### 2단계 · 저장소 내려받기 (Git 우선, 없으면 ZIP 자동 전환)
1. `git` 명령이 사용 가능하고 사용자가 ZIP 방식을 지정하지 않았으면 **방법 A(Git)**로 내려받아요.
2. `git`이 없거나 실패하면 즉시 **방법 B(ZIP)**로 전환해요. (비전공자 PC에서도 추가 프로그램 설치 없이 동작해요.)

#### 방법 A · Git이 있을 때
- 빈 현재 폴더에 설치:
  ```bash
  git clone https://github.com/leekim2825/dalsaeng-ark.git .
  ```
- 새 폴더(`DEST`)에 설치:
  ```bash
  git clone https://github.com/leekim2825/dalsaeng-ark.git "<DEST>"
  ```

#### 방법 B · Git이 없을 때 (ZIP 내려받기)
GitHub ZIP을 풀면 최상위에 `dalsaeng-ark-main/` 폴더가 한 겹 더 생겨요. 그 안의 **숨김 파일·폴더(`.agents`, `.claude`, `.gitignore`, `Obsidian/.obsidian`)까지 빠짐없이** `DEST` 루트로 옮기고, 임시 ZIP과 빈 폴더를 정리해요.

- **Windows (PowerShell 5.1+ / 7+)**
  ```powershell
  $dest = "<DEST>"
  New-Item -ItemType Directory -Force -Path $dest | Out-Null
  $zip = Join-Path $env:TEMP "dalsaeng-ark-main.zip"
  $tmp = Join-Path $env:TEMP ("dalsaeng-ark-extract-" + [guid]::NewGuid().ToString("N"))
  Invoke-WebRequest -Uri "https://github.com/leekim2825/dalsaeng-ark/archive/refs/heads/main.zip" -OutFile $zip
  Expand-Archive -Path $zip -DestinationPath $tmp -Force
  $root = (Get-ChildItem -Path $tmp -Directory | Select-Object -First 1).FullName
  Get-ChildItem -Path $root -Force | Move-Item -Destination $dest -Force
  Remove-Item -Path $zip, $tmp -Recurse -Force
  ```
  *(`Get-ChildItem`에 `-Force`를 붙여 숨김 파일과 폴더를 포함해요.)*

- **macOS / Linux (bash / zsh)**
  ```bash
  DEST="<DEST>"
  mkdir -p "$DEST"
  TMP_DIR="$(mktemp -d)"
  ZIP_FILE="$TMP_DIR/dalsaeng-ark-main.zip"
  curl -fsSL "https://github.com/leekim2825/dalsaeng-ark/archive/refs/heads/main.zip" -o "$ZIP_FILE"
  unzip -q "$ZIP_FILE" -d "$TMP_DIR/extracted"
  SRC_DIR="$(find "$TMP_DIR/extracted" -mindepth 1 -maxdepth 1 -type d | head -n 1)"
  cp -a "$SRC_DIR/." "$DEST/"
  rm -rf "$TMP_DIR"
  ```
  *(`"$SRC_DIR/."` 끝의 점(`.`)까지 써서 숨김 파일과 폴더를 포함해 복사해요.)*

### 3단계 · 설치 무결성 확인
1. `DEST` 안에 다음 핵심 파일이 모두 있는지 확인해요.
   - `AGENTS.md`
   - `CLAUDE.md`
   - `.agents/skills/onboarding/SKILL.md`
   - `.claude/skills/onboarding/SKILL.md`
   - `.claude/settings.json`
   - `Agents/000 대표실/조직표.md`
   - `Obsidian/README.md`
2. `python` 또는 `python3`가 설치되어 있으면 `DEST`에서 자가 점검을 돌려요:
   ```bash
   python "Agents/900 총무/도구/test_harness.py"
   ```
   *(macOS/Linux에서 `python3`만 있다면 `python3`로 실행해요. 자동 훅을 쓰려면 사용 중인 도구 설정인 `.agents/hooks.json` 또는 `.claude/settings.json`의 훅 명령도 `python3`로 맞춰요.)*
3. Python이 설치되어 있지 않아도 걱정할 필요 없어요! 핵심 하네스·스킬 12개·옵시디언 볼트는 Python 없이도 정상 작동하니, "Python이 없어 자동 점검 스크립트만 건너뛰었고 기본 설치는 완료됐어요"라고 부드럽게 알려 줘요.

### 4단계 · 완료 안내 및 다음 단계
설치가 끝나면 아래 두 경우 중 하나에 맞춰 한국어 존댓말(해요체)로 짧고 친절하게 보고해요.

- **현재 열려 있는 폴더에 바로 설치한 경우**:
  1. 설치 완료 위치와 확인 결과(스킬 12개, `AGENTS.md`, `Obsidian/` 준비 완료)를 알려 줘요.
  2. 사용자가 이미 초기 세팅까지 요청했다면 `.agents/skills/onboarding/SKILL.md`를 읽고 5문항 온보딩을 바로 시작해요. 그렇지 않다면 **"이제 `"시작해 줘"`라고 말씀하시면 전공·과목 맞춤 세팅을 바로 시작할게요!"**라고 안내해요.
- **새 폴더(`Documents/dalsaeng-ark` 등)에 설치한 경우**:
  1. 설치된 정확한 전체 폴더 경로를 알려 줘요.
  2. 아래 3줄을 안내해요:
     - **안티그래비티**: `파일 → 폴더 열기`로 방금 설치된 `dalsaeng-ark` 폴더를 열어 주세요. (그 창에서 `AGENTS.md`와 스킬 12개가 자동으로 켜져요!)
     - **첫 한마디**: 새 창 채팅에 **`"시작해 줘"`**라고 입력하면 3분 맞춤 세팅이 시작돼요.
     - **옵시디언**: 옵시디언 앱에서 `폴더를 보관함으로 열기`로 `dalsaeng-ark/Obsidian` 폴더를 선택해 주세요.

## Claude Code 또는 Codex에서 열기

1. 위 Git 또는 ZIP 절차로 받은 `dalsaeng-ark` 폴더에서 터미널을 열어요.
2. Claude Code는 `claude`를 실행해요. `CLAUDE.md`가 공통 규칙 `AGENTS.md`를 불러오고, `.claude/skills/`의 스킬 12개를 사용해요. 프로젝트 설정을 검토해 허용하면 Python을 사용하는 개인정보 검사 훅도 켜져요.
3. Codex는 `codex`를 실행해요. 같은 `AGENTS.md`와 `.agents/skills/`의 스킬 원본을 사용해요. 설정 검토 창이 나오면 내용을 확인하고 선택해요. 저장 파일의 민감정보는 `python "Agents/900 총무/도구/secret_guard.py" --scan .`으로 점검할 수 있어요.
4. 대화에서 **`"시작해 줘"`**라고 입력해요. 초기 세팅 중 카카오톡 받은 파일 폴더를 연결하거나 건너뛸 수 있어요. 연결한 경로는 방주 루트의 Git 제외 파일 `.dalsaeng.local.json`에 저장돼요.
