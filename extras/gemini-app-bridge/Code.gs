/**
 * 달생의 방주 — Gemini 앱 ↔ Google Drive 옵시디언 볼트 자동 동기화 브리지
 *
 * 사용법:
 * 1. Google Drive에 `[달생_동기화함]` 문서를 만들고 `동기화함_초기문구.txt`를 붙여넣어요.
 * 2. 상단 메뉴 [확장 프로그램] → [Apps Script]에 이 파일 전체를 붙여넣고 저장해요.
 * 3. 문서를 새로고침한 뒤 상단 [달생의 방주] → [1분마다 자동 동기화 켜기]를 눌러요.
 */

const VAULT_ROOT_FOLDER_NAME = 'ObsidianVault';
const SYNC_INTERVAL_MINUTES = 1;
const MENU_TITLE = '달생의 방주';
const TRIGGER_HANDLER = 'syncVaultFromDoc';
const LOG_HEADER = '--- 최근 동기화 기록 ---';
const MAX_LOG_LINES = 30;

// 줄 시작(^)과 줄 끝($)에 고정해 본문 안내 문구 안의 예시가 잘못 지워지지 않게 해요.
const BLOCK_REGEX = /^[ \t]*={3,}\s*VAULT_WRITE\s*={3,}[ \t]*$([\s\S]*?)^[ \t]*={3,}\s*END_WRITE\s*={3,}[ \t]*$/gm;

/**
 * 문서를 열 때마다 상단에 [달생의 방주] 전용 메뉴를 추가해요.
 */
function onOpen() {
  DocumentApp.getUi()
    .createMenu(MENU_TITLE)
    .addItem('지금 볼트 동기화 실행', 'runManualSync')
    .addSeparator()
    .addItem('1분마다 자동 동기화 켜기', 'enableAutoSync')
    .addItem('자동 동기화 끄기', 'disableAutoSync')
    .addToUi();
}

/**
 * 메뉴에서 수동으로 동기화를 실행하고 결과를 팝업으로 알려 줘요.
 */
function runManualSync() {
  const ui = DocumentApp.getUi();
  const result = syncVaultFromDoc();
  if (result.total === 0) {
    ui.alert(MENU_TITLE, '동기화할 새 기록이 아직 없어요.\n제미나이에게 먼저 노트를 작성해 달라고 요청해 보세요.', ui.ButtonSet.OK);
    return;
  }
  const failedNote =
    result.failed > 0
      ? '\n실패한 블록은 데이터 유실을 막기 위해 문서에 그대로 남겨 두었어요. 경로·형식 오타를 고친 뒤 다시 실행해 주세요.\n'
      : '';
  const summary =
    '동기화를 마쳤어요!\n\n' +
    '• 성공: ' + result.succeeded + '건\n' +
    '• 실패: ' + result.failed + '건\n' +
    failedNote + '\n' +
    '자세한 내용은 문서 아래쪽 동기화 기록에서 확인할 수 있어요.';
  ui.alert(MENU_TITLE, summary, ui.ButtonSet.OK);
}

/**
 * 1분마다 자동으로 syncVaultFromDoc를 실행하는 트리거를 켜요.
 */
function enableAutoSync() {
  removeSyncTriggers_();
  ScriptApp.newTrigger(TRIGGER_HANDLER)
    .timeBased()
    .everyMinutes(SYNC_INTERVAL_MINUTES)
    .create();

  DocumentApp.getUi().alert(
    MENU_TITLE,
    '1분마다 자동 동기화를 켰어요!\n이제 제미나이가 동기화함에 글을 쓰면 최대 1분 안에 Google Drive의 ' +
      VAULT_ROOT_FOLDER_NAME +
      ' 폴더에 자동 저장돼요.',
    DocumentApp.getUi().ButtonSet.OK
  );
}

/**
 * 켜져 있는 자동 동기화 트리거를 모두 꺼요.
 */
function disableAutoSync() {
  const removed = removeSyncTriggers_();
  DocumentApp.getUi().alert(
    MENU_TITLE,
    removed > 0
      ? '자동 동기화를 껐어요. 필요할 때 메뉴에서 언제든 다시 켤 수 있어요.'
      : '현재 켜져 있는 자동 동기화가 없어요.',
    DocumentApp.getUi().ButtonSet.OK
  );
}

/**
 * 동기화함 문서에서 VAULT_WRITE 블록을 찾아 Google Drive 볼트에 반영해요.
 * 성공한 블록(CREATED/UPDATED/APPENDED)만 정리하고, 실패한 블록은 문서에 그대로 보존해요.
 * @return {{total: number, succeeded: number, failed: number}}
 */
function syncVaultFromDoc() {
  const lock = LockService.getDocumentLock();
  if (!lock.tryLock(5000)) {
    return { total: 0, succeeded: 0, failed: 0 };
  }

  try {
    const doc = DocumentApp.getActiveDocument();
    const body = doc.getBody();
    // Google Docs의 Shift+Enter(\v)와 다양한 줄바꿈(\r\n, \r)을 \n으로 통일해요.
    const rawText = body.getText().replace(/\r\n|\r|\v/g, '\n');

    BLOCK_REGEX.lastIndex = 0;
    const blockMatches = [];
    let match;
    while ((match = BLOCK_REGEX.exec(rawText)) !== null) {
      blockMatches.push({
        fullMatch: match[0],
        body: match[1],
        start: match.index,
        end: match.index + match[0].length
      });
    }

    if (blockMatches.length === 0) {
      return { total: 0, succeeded: 0, failed: 0 };
    }

    const rootFolder = getOrCreateRootFolder_(VAULT_ROOT_FOLDER_NAME);
    const timestamp = Utilities.formatDate(
      new Date(),
      Session.getScriptTimeZone() || 'Asia/Seoul',
      'yyyy-MM-dd HH:mm:ss'
    );

    const newLogs = [];
    const keptParts = [];
    const failedBlocks = [];
    let cursor = 0;
    let succeeded = 0;
    let failed = 0;

    for (let i = 0; i < blockMatches.length; i++) {
      const item = blockMatches[i];
      keptParts.push(rawText.slice(cursor, item.start));
      cursor = item.end;

      try {
        const parsed = parseVaultBlock_(item.body);
        const normalized = sanitizeRelativePath_(parsed.path);
        const targetFolder = getOrCreateNestedFolder_(rootFolder, normalized.folders);
        const modeLabel = writeMarkdownFile_(
          targetFolder,
          normalized.fileName,
          parsed.content,
          parsed.action
        );
        succeeded++;
        newLogs.push('[' + timestamp + '] 완료: ' + normalized.fullPath + ' (' + modeLabel + ')');
      } catch (err) {
        failed++;
        // 파싱·경로 오류가 난 블록은 원본 그대로 남겨 오타 때문에 글이 날아가지 않게 보호해요.
        failedBlocks.push(item.fullMatch);
        const msg = err && err.message ? err.message : String(err);
        newLogs.push('[' + timestamp + '] 실패(블록 보존): ' + msg);
      }
    }
    keptParts.push(rawText.slice(cursor));

    const baseWithoutBlocks = keptParts.join('').replace(/\n{3,}/g, '\n\n').trim();
    const updatedText = appendSyncLogs_(baseWithoutBlocks, newLogs, MAX_LOG_LINES, failedBlocks);
    body.setText(updatedText);

    return { total: blockMatches.length, succeeded: succeeded, failed: failed };
  } finally {
    lock.releaseLock();
  }
}

/**
 * VAULT_WRITE 내부 텍스트에서 PATH, ACTION, CONTENT를 파싱해요.
 * @param {string} blockBody
 * @return {{path: string, action: string, content: string}}
 */
function parseVaultBlock_(blockBody) {
  const text = blockBody.replace(/\r\n|\r|\v/g, '\n');
  const contentSepRegex = /^[ \t]*-{3,}\s*CONTENT\s*-{3,}[ \t]*$/im;
  const sepMatch = contentSepRegex.exec(text);
  if (!sepMatch) {
    throw new Error('---CONTENT--- 구분선이 없어 본문을 읽지 못했어요.');
  }

  const headerPart = text.slice(0, sepMatch.index);
  let contentPart = text.slice(sepMatch.index + sepMatch[0].length);
  contentPart = contentPart.replace(/^\n/, '').replace(/\n$/, '');

  const pathMatch = headerPart.match(/^[ \t]*PATH\s*:\s*(.+?)[ \t]*$/im);
  if (!pathMatch || !pathMatch[1].trim()) {
    throw new Error('PATH 항목이 비어 있어요.');
  }

  const actionMatch = headerPart.match(/^[ \t]*ACTION\s*:\s*(.+?)[ \t]*$/im);
  const rawAction = actionMatch ? actionMatch[1].trim().toUpperCase() : 'CREATE_OR_REPLACE';

  if (rawAction !== 'CREATE_OR_REPLACE' && rawAction !== 'APPEND') {
    throw new Error('지원하지 않는 ACTION이에요: ' + rawAction + ' (CREATE_OR_REPLACE 또는 APPEND만 가능)');
  }

  return {
    path: pathMatch[1].trim(),
    action: rawAction,
    content: contentPart
  };
}

/**
 * 상대 경로를 검증하고 .md 확장자를 자동으로 붙여 안전한 폴더/파일명으로 나눠요.
 * 상위 폴더 이동(..)이나 위험한 문자는 차단해요.
 * @param {string} rawPath
 * @return {{folders: string[], fileName: string, fullPath: string}}
 */
function sanitizeRelativePath_(rawPath) {
  const cleaned = String(rawPath || '').trim().replace(/\\/g, '/');
  if (!cleaned) {
    throw new Error('파일 경로가 비어 있어요.');
  }
  if (cleaned.startsWith('/') || cleaned.startsWith('~') || cleaned.indexOf('..') !== -1) {
    throw new Error('허용되지 않은 경로예요 (절대 경로 또는 상위 폴더 이동 ".." 불가): ' + cleaned);
  }

  const segments = cleaned.split('/').map(function (seg) {
    return seg.trim();
  }).filter(function (seg) {
    return seg.length > 0;
  });

  if (segments.length === 0) {
    throw new Error('유효한 파일 경로가 아니에요: ' + cleaned);
  }

  const illegalChars = /[:*?"<>|\x00-\x1F]/;
  for (let i = 0; i < segments.length; i++) {
    const seg = segments[i];
    if (seg === '.' || seg === '..' || illegalChars.test(seg)) {
      throw new Error('경로에 사용할 수 없는 문자가 들어 있어요: ' + seg);
    }
  }

  let fileName = segments.pop();
  if (!/\.md$/i.test(fileName)) {
    fileName = fileName + '.md';
  }

  const fullPath = segments.length > 0 ? segments.join('/') + '/' + fileName : fileName;
  return {
    folders: segments,
    fileName: fileName,
    fullPath: fullPath
  };
}

/**
 * Google Drive 최상위 폴더 아래에서 볼트 루트 폴더를 찾거나 새로 만들어요.
 * @param {string} folderName
 * @return {GoogleAppsScript.Drive.Folder}
 */
function getOrCreateRootFolder_(folderName) {
  const root = DriveApp.getRootFolder();
  const iter = root.getFoldersByName(folderName);
  if (iter.hasNext()) {
    return iter.next();
  }
  return root.createFolder(folderName);
}

/**
 * 하위 폴더 경로를 재귀적으로 따라가며 없는 폴더는 자동으로 만들어요.
 * @param {GoogleAppsScript.Drive.Folder} parentFolder
 * @param {string[]} folderSegments
 * @return {GoogleAppsScript.Drive.Folder}
 */
function getOrCreateNestedFolder_(parentFolder, folderSegments) {
  let current = parentFolder;
  for (let i = 0; i < folderSegments.length; i++) {
    const name = folderSegments[i];
    const iter = current.getFoldersByName(name);
    if (iter.hasNext()) {
      current = iter.next();
    } else {
      current = current.createFolder(name);
    }
  }
  return current;
}

/**
 * 마크다운 파일을 새로 만들거나 기존 파일을 제자리(setContent)에서 갱신해 중복을 막아요.
 * @param {GoogleAppsScript.Drive.Folder} folder
 * @param {string} fileName
 * @param {string} content
 * @param {string} action
 * @return {string}
 */
function writeMarkdownFile_(folder, fileName, content, action) {
  const iter = folder.getFilesByName(fileName);
  if (iter.hasNext()) {
    const existing = iter.next();
    if (action === 'APPEND') {
      const prev = existing.getBlob().getDataAsString('UTF-8').replace(/\s+$/, '');
      const merged = prev ? prev + '\n\n' + content : content;
      existing.setContent(merged);
      return 'APPENDED';
    }
    existing.setContent(content);
    return 'UPDATED';
  }

  folder.createFile(fileName, content, MimeType.PLAIN_TEXT);
  return action === 'APPEND' ? 'CREATED(APPEND)' : 'CREATED';
}

/**
 * 문서 상단 안내 문구와 실패한 블록은 그대로 보존하고, 아래쪽 동기화 기록만 깔끔하게 갱신해요.
 * @param {string} baseText
 * @param {string[]} newLogLines
 * @param {number} maxLines
 * @param {string[]=} failedBlocks
 * @return {string}
 */
function appendSyncLogs_(baseText, newLogLines, maxLines, failedBlocks) {
  const markerIndex = baseText.indexOf(LOG_HEADER);
  let headerSection = baseText;
  let existingLogs = [];

  if (markerIndex !== -1) {
    headerSection = baseText.slice(0, markerIndex).trim();
    const rawLogSection = baseText.slice(markerIndex + LOG_HEADER.length).trim();
    if (rawLogSection) {
      existingLogs = rawLogSection.split('\n').map(function (line) {
        return line.trim();
      }).filter(function (line) {
        return line.length > 0;
      });
    }
  }

  const combinedLogs = newLogLines.concat(existingLogs).slice(0, maxLines);
  const parts = [];
  if (headerSection) {
    parts.push(headerSection);
  }
  if (failedBlocks && failedBlocks.length > 0) {
    parts.push(failedBlocks.join('\n\n'));
  }
  parts.push(LOG_HEADER + '\n' + combinedLogs.join('\n'));
  return parts.join('\n\n') + '\n';
}

/**
 * 이 스크립트가 등록한 기존 동기화 트리거를 정리해 중복 실행을 막아요.
 * @return {number}
 */
function removeSyncTriggers_() {
  const triggers = ScriptApp.getProjectTriggers();
  let removed = 0;
  for (let i = 0; i < triggers.length; i++) {
    if (triggers[i].getHandlerFunction() === TRIGGER_HANDLER) {
      ScriptApp.deleteTrigger(triggers[i]);
      removed++;
    }
  }
  return removed;
}
