# 900 총무 — 자동 점검 · 안전 도구

**달생의 방주**에서는 같은 실수가 두 번 나오면 지침 문장을 길게 늘리지 않고, 여기 들어 있는 파이썬 자동 검사 도구로 기계적으로 막아요.

모든 스크립트는 **Python 3 표준 라이브러리만 사용**하므로 `pip install` 없이 Windows·macOS·Linux 어디서나 바로 실행할 수 있어요.

---

## 도구 목록

| 스크립트 | 역할 | 실행 시점 |
| :--- | :--- | :--- |
| `도구/vault_audit.py` | 옵시디언 볼트(`Obsidian/`)의 깨진 `[[위키링크]]`, 중복 파일명, 누락된 YAML 프론트매터, 빈 노트를 점검해요. | 노트 정리 후 수시로 (`vault-audit` 스킬) |
| `도구/secret_guard.py` | API 키, 주민등록번호, 휴대폰 번호(`010-...`), 비밀번호 할당 같은 민감정보가 저장되거나 공개되지 않도록 막아 줘요. | Antigravity `PreToolUse` 훅 자동 실행 + `--scan` 수동 일괄 점검 |
| `도구/test_harness.py` | `AGENTS.md`, 12개 스킬, 훅 설정, 민감정보 가드, 옵시디언 감사, 전체 문서 상대 링크, 제미나이 브리지, 공개 안전성을 한 번에 종합 검증해요. | 구조·스킬·도구를 고친 뒤 또는 배포 전 |

---

## 실행 방법

저장소 최상위 폴더(`dalsaeng-ark/`)에서 터미널을 열고 아래 명령을 실행하세요.

### 1. 옵시디언 볼트 점검

```bash
# 사람이 읽기 쉬운 한국어 요약 출력
python "Agents/900 총무/도구/vault_audit.py"

# 자동화·스크립트 연동용 JSON 출력
python "Agents/900 총무/도구/vault_audit.py" --json

# 다른 경로의 볼트를 지정해서 점검
python "Agents/900 총무/도구/vault_audit.py" --vault "Obsidian"
```

### 2. 하네스 전체 자가 점검 (8개 항목)

```bash
python "Agents/900 총무/도구/test_harness.py"
```

### 3. 민감정보 가드 (`secret_guard.py`) — 자동 훅 & 수동 스캔

`secret_guard.py`는 두 가지 방식으로 활용할 수 있어요.

#### (1) 자동 `PreToolUse` 훅 모드 (기본)
- Antigravity가 파일을 새로 쓰거나(`write_file`) 수정(`edit_file`)하기 직전에 `.agents/hooks.json` 설정에 따라 자동으로 실행돼요.
- API 키(OpenAI·Anthropic·Google·GitHub·AWS), 주민등록번호, 휴대폰 번호, 비밀번호 할당 패턴이 감지되면 `{"decision": "ask", ...}`를 반환해 저장 전 확인 창을 띄워 줘요.
- 직접 훅 동작을 확인해 보고 싶다면 표준 입력(stdin)으로 테스트 JSON을 넘겨 볼 수 있어요.

```bash
echo '{"toolCall":{"name":"write_file","args":{"Path":"note.md","Content":"안전한 일반 노트입니다."}}}' | python "Agents/900 총무/도구/secret_guard.py"
```

#### (2) 수동 폴더·파일 일괄 점검 모드 (`--scan`)
- Git에 올리기 전이나 온보딩 직후, 내 폴더 전체에 민감정보가 섞여 있지 않은지 한 번에 훑어볼 때 써요.
- 이상이 없으면 종료 코드 `0`, 민감정보 패턴이 발견되면 종료 코드 `1`로 끝나요.

```bash
# 저장소 전체 점검
python "Agents/900 총무/도구/secret_guard.py" --scan .

# 특정 폴더나 파일만 점검
python "Agents/900 총무/도구/secret_guard.py" --scan "Obsidian"
```

---

## 운영체제별 실행 팁

> **Windows 팁**: `python` 명령어가 없다고 나오면 `python` 대신 `py`를 써 보세요. (예: `py "Agents/900 총무/도구/vault_audit.py"`)

> **macOS · Linux 팁**: 기본 셸에 `python` 대신 `python3`만 설치되어 있다면 터미널 명령에서 `python3`를 사용하고, 자동 훅이 정상 동작하도록 `.agents/hooks.json` 안의 `"python ..."`도 `"python3 ..."`로 바꿔 주세요.
