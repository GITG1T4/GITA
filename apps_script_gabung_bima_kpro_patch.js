/*
Patch Apps Script untuk sheet: GABUNG BIMA KPRO

Tujuan:
- Menggabungkan semua baris BIMA dan KPRO ke satu sheet output.
- Kolom output A:AC mengikuti struktur gabungan BIMA.
- Untuk baris BIMA, output A:AC diambil dari BIMA A:AC.
- Untuk baris KPRO, output A:AC diambil dari mapping KPRO yang diberikan.
- Kolom KPRO tambahan D,E,F,H,...BO ditambahkan setelah output AC.

Cara pakai:
1. Buka Apps Script.
2. Paste file ini di bawah Code.gs atau file baru misalnya GabungBimaKpro.gs.
3. Sesuaikan nama sheet di GABUNG_BIMA_KPRO_CONFIG jika berbeda.
4. Jalankan function: runGabungBimaKpro
*/

const GABUNG_BIMA_KPRO_CONFIG = {
  bimaSheetName: 'DOWNLOAD BIMA',
  kproSheetName: 'DOWNLOAD KPRO',
  outputSheetName: 'GABUNG BIMA KPRO',
  headerRow: 1,
  dataStartRow: 2,
  writeChunkSize: 300
};

const GABUNG_MAIN_MAP = [
  { out: 'A', bima: 'A', kpro: 'U' },
  { out: 'B', bima: 'B', kpro: 'AH' },
  { out: 'C', bima: 'C', kpro: 'B' },
  { out: 'D', bima: 'D', kpro: 'K' },
  { out: 'E', bima: 'E', kpro: '' },
  { out: 'F', bima: 'F', kpro: 'M' },
  { out: 'G', bima: 'G', kpro: '' },
  { out: 'H', bima: 'H', kpro: 'C' },
  { out: 'I', bima: 'I', kpro: '' },
  { out: 'J', bima: 'J', kpro: 'AG' },
  { out: 'K', bima: 'K', kpro: 'AQ' },
  { out: 'L', bima: 'L', kpro: 'Q' },
  { out: 'M', bima: 'M', kpro: '' },
  { out: 'N', bima: 'N', kpro: 'P' },
  { out: 'O', bima: 'O', kpro: 'G' },
  { out: 'P', bima: 'P', kpro: '' },
  { out: 'Q', bima: 'Q', kpro: '' },
  { out: 'R', bima: 'R', kpro: '' },
  { out: 'S', bima: 'S', kpro: 'R' },
  { out: 'T', bima: 'T', kpro: 'AM' },
  { out: 'U', bima: 'U', kpro: '' },
  { out: 'V', bima: 'V', kpro: '' },
  { out: 'W', bima: 'W', kpro: '' },
  { out: 'X', bima: 'X', kpro: '' },
  { out: 'Y', bima: 'Y', kpro: 'AR' },
  { out: 'Z', bima: 'Z', kpro: 'V' },
  { out: 'AA', bima: 'AA', kpro: '' },
  { out: 'AB', bima: 'AB', kpro: '' },
  { out: 'AC', bima: 'AC', kpro: '' }
];

const GABUNG_KPRO_EXTRA_COLS = [
  'D', 'E', 'F', 'H', 'I', 'J', 'L', 'N', 'O', 'S', 'T', 'W', 'X', 'Y', 'Z',
  'AA', 'AB', 'AC', 'AD', 'AE', 'AF', 'AI', 'AJ', 'AK', 'AL', 'AN', 'AO', 'AP',
  'AS', 'AT', 'AU', 'AV', 'AW', 'AX', 'AY', 'AZ', 'BA', 'BB', 'BC', 'BD', 'BE',
  'BF', 'BG', 'BH', 'BI', 'BJ', 'BK', 'BL', 'BM', 'BN', 'BO'
];

function runGabungBimaKpro() {
  const lock = LockService.getScriptLock();
  if (!lock.tryLock(30000)) {
    throw new Error('Proses GABUNG BIMA KPRO masih berjalan. Coba lagi beberapa menit.');
  }

  try {
    buildGabungBimaKpro_();
  } finally {
    lock.releaseLock();
  }
}

function buildGabungBimaKpro_() {
  const cfg = GABUNG_BIMA_KPRO_CONFIG;
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  const bimaSheet = ss.getSheetByName(cfg.bimaSheetName);
  const kproSheet = ss.getSheetByName(cfg.kproSheetName);

  if (!bimaSheet) throw new Error('Sheet BIMA tidak ditemukan: ' + cfg.bimaSheetName);
  if (!kproSheet) throw new Error('Sheet KPRO tidak ditemukan: ' + cfg.kproSheetName);

  const bimaValues = getUsedRangeValuesForGabung_(bimaSheet);
  const kproValues = getUsedRangeValuesForGabung_(kproSheet);
  const bimaHeader = bimaValues[cfg.headerRow - 1] || [];
  const kproHeader = kproValues[cfg.headerRow - 1] || [];

  const outputHeaders = buildGabungHeaders_(bimaHeader, kproHeader);
  const outputRows = [];

  appendBimaRowsToGabung_(bimaValues, outputRows, outputHeaders.length);
  appendKproRowsToGabung_(kproValues, outputRows, outputHeaders.length);

  let outputSheet = ss.getSheetByName(cfg.outputSheetName);
  if (!outputSheet) {
    outputSheet = ss.insertSheet(cfg.outputSheetName);
  }

  const requiredRows = Math.max(outputRows.length + 1, 2);
  ensureSheetSizeForGabung_(outputSheet, requiredRows, outputHeaders.length);

  const filter = outputSheet.getFilter();
  if (filter) filter.remove();

  clearGabungOutput_(outputSheet, outputHeaders.length);
  outputSheet.getRange(1, 1, 1, outputHeaders.length).setValues([outputHeaders]);

  if (outputRows.length > 0) {
    writeRowsInChunksForGabung_(
      outputSheet,
      2,
      1,
      outputRows,
      outputHeaders.length,
      cfg.writeChunkSize
    );
  }

  formatGabungBimaKproSheet_(outputSheet, outputHeaders.length);
  SpreadsheetApp.flush();
}

function buildGabungHeaders_(bimaHeader, kproHeader) {
  const mainHeaders = GABUNG_MAIN_MAP.map(function(map) {
    const bimaIndex = columnLetterToIndexForGabung_(map.bima);
    const kproIndex = columnLetterToIndexForGabung_(map.kpro);
    const bimaName = bimaIndex >= 0 ? String(bimaHeader[bimaIndex] || '').trim() : '';
    const kproName = kproIndex >= 0 ? String(kproHeader[kproIndex] || '').trim() : '';
    return bimaName || kproName || ('GABUNG_' + map.out);
  });

  const extraHeaders = GABUNG_KPRO_EXTRA_COLS.map(function(letter) {
    const index = columnLetterToIndexForGabung_(letter);
    const name = index >= 0 ? String(kproHeader[index] || '').trim() : '';
    return name || ('KPRO_' + letter);
  });

  return mainHeaders.concat(extraHeaders);
}

function appendBimaRowsToGabung_(values, outputRows, colCount) {
  const cfg = GABUNG_BIMA_KPRO_CONFIG;
  for (let r = cfg.dataStartRow - 1; r < values.length; r++) {
    const sourceRow = values[r] || [];
    if (isBlankRowForGabung_(sourceRow)) continue;

    const out = new Array(colCount).fill('');
    GABUNG_MAIN_MAP.forEach(function(map, index) {
      const bimaIndex = columnLetterToIndexForGabung_(map.bima);
      out[index] = bimaIndex >= 0 ? sourceRow[bimaIndex] || '' : '';
    });
    outputRows.push(out);
  }
}

function appendKproRowsToGabung_(values, outputRows, colCount) {
  const cfg = GABUNG_BIMA_KPRO_CONFIG;
  const extraStartIndex = GABUNG_MAIN_MAP.length;

  for (let r = cfg.dataStartRow - 1; r < values.length; r++) {
    const sourceRow = values[r] || [];
    if (isBlankRowForGabung_(sourceRow)) continue;

    const out = new Array(colCount).fill('');
    GABUNG_MAIN_MAP.forEach(function(map, index) {
      const kproIndex = columnLetterToIndexForGabung_(map.kpro);
      out[index] = kproIndex >= 0 ? sourceRow[kproIndex] || '' : '';
    });

    GABUNG_KPRO_EXTRA_COLS.forEach(function(letter, offset) {
      const kproIndex = columnLetterToIndexForGabung_(letter);
      out[extraStartIndex + offset] = kproIndex >= 0 ? sourceRow[kproIndex] || '' : '';
    });

    outputRows.push(out);
  }
}

function getUsedRangeValuesForGabung_(sheet) {
  const lastRow = sheet.getLastRow();
  const lastCol = sheet.getLastColumn();
  if (lastRow < 1 || lastCol < 1) return [[]];
  return sheet.getRange(1, 1, lastRow, lastCol).getValues();
}

function isBlankRowForGabung_(row) {
  return !row || row.every(function(value) {
    return value === '' || value === null || value === undefined;
  });
}

function columnLetterToIndexForGabung_(letter) {
  if (!letter) return -1;
  const clean = String(letter).trim().toUpperCase();
  if (!clean) return -1;

  let number = 0;
  for (let i = 0; i < clean.length; i++) {
    const code = clean.charCodeAt(i);
    if (code < 65 || code > 90) return -1;
    number = number * 26 + (code - 64);
  }
  return number - 1;
}

function ensureSheetSizeForGabung_(sheet, requiredRows, requiredCols) {
  const currentRows = sheet.getMaxRows();
  const currentCols = sheet.getMaxColumns();

  if (currentRows < requiredRows) {
    sheet.insertRowsAfter(currentRows, requiredRows - currentRows);
  }

  if (currentCols < requiredCols) {
    sheet.insertColumnsAfter(currentCols, requiredCols - currentCols);
  }
}

function clearGabungOutput_(sheet, colCount) {
  const lastRow = Math.max(sheet.getLastRow(), 2);
  sheet.getRange(1, 1, lastRow, colCount).clearContent();
}

function writeRowsInChunksForGabung_(sheet, startRow, startCol, rows, colCount, chunkSize) {
  if (!rows || rows.length === 0) return;

  const size = chunkSize || 300;
  const maxRetry = 5;

  for (let i = 0; i < rows.length; i += size) {
    const chunk = rows.slice(i, i + size);

    for (let attempt = 1; attempt <= maxRetry; attempt++) {
      try {
        sheet.getRange(startRow + i, startCol, chunk.length, colCount).setValues(chunk);
        SpreadsheetApp.flush();
        Utilities.sleep(400);
        break;
      } catch (err) {
        Logger.log(
          'Gagal tulis GABUNG BIMA KPRO row ' +
          (startRow + i) +
          '-' +
          (startRow + i + chunk.length - 1) +
          ' attempt ' +
          attempt +
          ': ' +
          err
        );

        if (attempt === maxRetry) throw err;
        Utilities.sleep(1000 * attempt);
      }
    }
  }
}

function formatGabungBimaKproSheet_(sheet, colCount) {
  sheet.setFrozenRows(1);
  sheet.getRange(1, 1, 1, colCount)
    .setFontWeight('bold')
    .setBackground('#17365d')
    .setFontColor('#ffffff');
  sheet.autoResizeColumns(1, Math.min(colCount, 30));
}
