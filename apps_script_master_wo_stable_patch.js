/*
Patch Apps Script untuk error:
- Service Spreadsheets failed while accessing document
- Unexpected token '}' setelah replace function tidak utuh

Cara pakai:
1. Buka Apps Script.
2. Cari: function buildMasterWoAnalysis_() {
3. Hapus mulai dari function buildMasterWoAnalysis_() sampai tepat sebelum:
   function processBimaRows_(...)
4. Paste blok function buildMasterWoAnalysis_() dari file ini.
5. Cari dan hapus helper lama:
   function ensureSheetSize_(...)
   function writeRowsInChunks_(...)
6. Paste helper dari bagian bawah file ini.
7. Save, lalu run runBuildMasterWoAnalysis atau trigger existing.

Catatan:
- Patch ini sengaja tidak mengubah processBimaRows_, processKproRows_,
  finalizeMasterRow_, buildHeaderMap_, dan formatMasterSheet_.
- Tujuannya mengurangi beban Spreadsheet API: baca hanya used range, clear
  hanya area berisi data, tulis batch kecil + retry, dan pakai lock supaya
  tidak ada proses paralel menabrak sheet yang sama.
*/

function buildMasterWoAnalysis_() {
  const lock = LockService.getScriptLock();
  if (!lock.tryLock(30000)) {
    throw new Error('MASTER WO ANALYSIS masih diproses oleh eksekusi lain. Coba lagi beberapa menit.');
  }

  try {
    const ss = SpreadsheetApp.getActiveSpreadsheet();
    const bimaSheet = ss.getSheetByName(SA_CONFIG.bimaSheet);
    const kproSheet = ss.getSheetByName(SA_CONFIG.kproSheet);

    if (!bimaSheet) throw new Error('Sheet DOWNLOAD BIMA tidak ditemukan.');
    if (!kproSheet) throw new Error('Sheet DOWNLOAD KPRO tidak ditemukan.');

    const bimaValues = getUsedRangeValues_(bimaSheet);
    const kproValues = getUsedRangeValues_(kproSheet);

    if (bimaValues.length < 2 && kproValues.length < 2) {
      throw new Error('Data BIMA dan KPRO kosong.');
    }

    const bimaHeader = buildHeaderMap_(bimaValues[0] || []);
    const kproHeader = buildHeaderMap_(kproValues[0] || []);

    const master = [];
    const woIndex = {};
    const scIndex = {};
    const serviceIndex = {};

    processBimaRows_(bimaValues, bimaHeader, master, woIndex, scIndex, serviceIndex);
    processKproRows_(kproValues, kproHeader, master, woIndex, scIndex, serviceIndex);

    const outputHeaders = [
      'WORKORDER',
      'WORKORDER_BIMA',
      'WORKORDER_KPRO',
      'SC_ORDER',
      'SERVICE_NO',
      'CUSTOMER_NAME',
      'STO',
      'STATUS_BIMA',
      'STATUS_KPRO',
      'FINAL_STATUS',
      'SOURCE_AVAILABLE',
      'TGL_CREATED',
      'TGL_MANJA',
      'UMUR_ORDER',
      'KATEGORI_MANJA',
      'VALIDASI',
      'ACTION',
      'PRODUCT',
      'CRM_ORDER_TYPE',
      'OWNER_GROUP',
      'TECHNICIAN_KPRO',
      'ODP_NAME',
      'ADDRESS',
      'CONTACT_NUMBER',
      'KENDALA_KPRO',
      'BIMA_ROWS',
      'KPRO_ROWS',
      'LAST_REFRESH'
    ];

    const now = new Date();
    const output = master.map(function(row) {
      finalizeMasterRow_(row);

      return [
        row.workorder || '',
        row.workorder_bima || '',
        row.workorder_kpro || '',
        row.sc_order || '',
        row.service_no || '',
        row.customer_name || '',
        row.sto || '',
        row.status_bima || '',
        row.status_kpro || '',
        row.final_status || '',
        row.source_available || '',
        row.tgl_created || '',
        row.tgl_manja || '',
        row.umur_order || '',
        row.kategori_manja || '',
        row.validasi || '',
        row.action || '',
        row.product || '',
        row.crm_order_type || '',
        row.owner_group || '',
        row.technician_kpro || '',
        row.odp_name || '',
        row.address || '',
        row.contact_number || '',
        row.kendala_kpro || '',
        row.bima_rows || 0,
        row.kpro_rows || 0,
        now
      ];
    });

    let masterSheet = ss.getSheetByName(SA_CONFIG.masterSheet);
    if (!masterSheet) {
      masterSheet = ss.insertSheet(SA_CONFIG.masterSheet);
    }

    const totalRowsNeeded = Math.max(output.length + 1, 2);
    const totalColsNeeded = outputHeaders.length;
    ensureSheetSize_(masterSheet, totalRowsNeeded, totalColsNeeded);

    const existingFilter = masterSheet.getFilter();
    if (existingFilter) existingFilter.remove();

    clearOutputArea_(masterSheet, totalColsNeeded);
    masterSheet.getRange(1, 1, 1, totalColsNeeded).setValues([outputHeaders]);

    if (output.length > 0) {
      writeRowsInChunks_(masterSheet, 2, 1, output, totalColsNeeded, 100);
    }

    formatMasterSheet_(masterSheet, totalColsNeeded);
    SpreadsheetApp.flush();
  } finally {
    lock.releaseLock();
  }
}

function getUsedRangeValues_(sheet) {
  const lastRow = sheet.getLastRow();
  const lastCol = sheet.getLastColumn();
  if (lastRow < 1 || lastCol < 1) return [[]];
  return sheet.getRange(1, 1, lastRow, lastCol).getValues();
}

function clearOutputArea_(sheet, colCount) {
  const lastRow = Math.max(sheet.getLastRow(), 2);
  if (lastRow > 0 && colCount > 0) {
    sheet.getRange(1, 1, lastRow, colCount).clearContent();
  }
}

function ensureSheetSize_(sheet, requiredRows, requiredCols) {
  const currentRows = sheet.getMaxRows();
  const currentCols = sheet.getMaxColumns();

  if (currentRows < requiredRows) {
    sheet.insertRowsAfter(currentRows, requiredRows - currentRows);
  }

  if (currentCols < requiredCols) {
    sheet.insertColumnsAfter(currentCols, requiredCols - currentCols);
  }
}

function writeRowsInChunks_(sheet, startRow, startCol, rows, colCount, chunkSize) {
  if (!rows || rows.length === 0) return;

  const size = chunkSize || 100;
  const maxRetry = 6;

  for (let i = 0; i < rows.length; i += size) {
    const rawChunk = rows.slice(i, i + size);
    const chunk = normalizeRowsForSetValues_(rawChunk, colCount);
    let success = false;

    for (let attempt = 1; attempt <= maxRetry; attempt++) {
      try {
        sheet.getRange(startRow + i, startCol, chunk.length, colCount).setValues(chunk);
        SpreadsheetApp.flush();
        Utilities.sleep(500);
        success = true;
        break;
      } catch (err) {
        Logger.log(
          'Gagal tulis MASTER chunk row ' +
          (startRow + i) +
          '-' +
          (startRow + i + chunk.length - 1) +
          ' attempt ' +
          attempt +
          ': ' +
          err
        );

        if (attempt === maxRetry) {
          throw new Error(
            'Gagal menulis MASTER WO ANALYSIS pada row ' +
            (startRow + i) +
            '-' +
            (startRow + i + chunk.length - 1) +
            '. Detail terakhir: ' +
            err
          );
        }

        Utilities.sleep(1200 * attempt);
      }
    }

    if (!success) {
      throw new Error('Gagal menulis chunk MASTER WO ANALYSIS pada row ' + (startRow + i));
    }
  }
}

function normalizeRowsForSetValues_(rows, colCount) {
  return rows.map(function(row) {
    const normalized = new Array(colCount);
    for (let c = 0; c < colCount; c++) {
      const value = row && row[c] !== undefined && row[c] !== null ? row[c] : '';
      normalized[c] = value;
    }
    return normalized;
  });
}
