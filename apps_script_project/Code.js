const SA_CONFIG = {
  bimaSheet: 'DOWNLOAD BIMA',
  kproSheet: 'DOWNLOAD KPRO',
  masterSheet: 'MASTER WO ANALYSIS',
  dashboardSheet: 'DASHBOARD HSA',
};

function onOpen() {
  SpreadsheetApp.getUi()
    .createMenu('SA Automation')
    .addItem('Refresh MASTER WO ANALYSIS', 'runBuildMasterWoAnalysis')
    .addItem('Refresh DASHBOARD HSA', 'runBuildDashboardHsa')
    .addItem('Refresh GABUNG BIMA KPRO', 'runGabungBimaKpro')
    .addItem('Audit Kolom MASTER/GABUNG', 'runAuditMasterGabungColumns')
    .addItem('Buat Trigger 1 Jam', 'createHourlyTrigger')
    .addItem('Hapus Trigger Otomatis', 'deleteHourlyTriggers')
    .addToUi();
}

function runBuildMasterWoAnalysis() {
  buildMasterWoAnalysis_();
  SpreadsheetApp.getActive().toast('MASTER WO ANALYSIS selesai. Jalankan Refresh DASHBOARD HSA jika dashboard perlu diperbarui.', 'SA Automation', 8);
}

function runBuildDashboardHsa() {
  buildDashboardHsa_();
}

function createHourlyTrigger() {
  deleteHourlyTriggers();

  ScriptApp.newTrigger('runBuildMasterWoAnalysis')
    .timeBased()
    .everyHours(1)
    .create();

  SpreadsheetApp.getUi().alert('Trigger otomatis setiap 1 jam sudah dibuat.');
}

function deleteHourlyTriggers() {
  const triggers = ScriptApp.getProjectTriggers();

  triggers.forEach(trigger => {
    if (trigger.getHandlerFunction() === 'runBuildMasterWoAnalysis') {
      ScriptApp.deleteTrigger(trigger);
    }
  });
}

function buildMasterWoAnalysis_() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  const bimaSheet = ss.getSheetByName(SA_CONFIG.bimaSheet);
  const kproSheet = ss.getSheetByName(SA_CONFIG.kproSheet);

  if (!bimaSheet) throw new Error('Sheet DOWNLOAD BIMA tidak ditemukan.');
  if (!kproSheet) throw new Error('Sheet DOWNLOAD KPRO tidak ditemukan.');

  const bimaValues = bimaSheet.getDataRange().getValues();
  const kproValues = kproSheet.getDataRange().getValues();

  if (bimaValues.length < 2 && kproValues.length < 2) {
    throw new Error('Data BIMA dan KPRO kosong.');
  }

  const bimaHeader = buildHeaderMap_(bimaValues[0]);
  const kproHeader = buildHeaderMap_(kproValues[0]);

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

  const output = master.map(row => {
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
  if (existingFilter) {
    existingFilter.remove();
  }

  const rowsToClear = Math.max(masterSheet.getLastRow(), 2);
masterSheet.getRange(1, 1, rowsToClear, totalColsNeeded).clearContent();

  masterSheet.getRange(1, 1, 1, outputHeaders.length).setValues([outputHeaders]);

  if (output.length > 0) {
    writeRowsInChunks_(masterSheet, 2, 1, output, outputHeaders.length, 200);
  }

  formatMasterSheet_(masterSheet, outputHeaders.length);
}

function processBimaRows_(values, header, master, woIndex, scIndex, serviceIndex) {
  for (let i = 1; i < values.length; i++) {
    const row = values[i];

    const workorder = getCell_(row, header, 'Workorder');
    const scOrder = getCell_(row, header, 'SC Order No/Track ID/CSRM No');
    const serviceNo = getCell_(row, header, 'Service No.');

    if (!workorder && !scOrder && !serviceNo) continue;

    const record = getOrCreateMasterRecord_(master, woIndex, scIndex, serviceIndex, workorder, scOrder, serviceNo);

    record.has_bima = true;
    record.bima_rows = (record.bima_rows || 0) + 1;

    record.workorder_bima = firstValue_(record.workorder_bima, workorder);
    record.workorder = firstValue_(record.workorder, workorder);
    record.sc_order = firstValue_(record.sc_order, scOrder);
    record.service_no = firstValue_(record.service_no, serviceNo);

    record.status_bima = firstValue_(record.status_bima, getCell_(row, header, 'Status'));
    record.customer_name = firstValue_(record.customer_name, getCell_(row, header, 'Customer Name'));
    record.sto = firstValue_(record.sto, getCell_(row, header, 'Workzone'));
    record.tgl_created = minDate_(record.tgl_created, parseDate_(getCell_(row, header, 'Date Created')));
    record.tgl_manja = firstDate_(record.tgl_manja, parseDate_(getCell_(row, header, 'Booking Date')));
    record.product = firstValue_(record.product, getCell_(row, header, 'Product Name'));
    record.crm_order_type = firstValue_(record.crm_order_type, getCell_(row, header, 'CRM Order Type'));
    record.owner_group = firstValue_(record.owner_group, getCell_(row, header, 'Owner Group'));
    record.address = firstValue_(record.address, getCell_(row, header, 'Address'));
    record.contact_number = firstValue_(record.contact_number, getCell_(row, header, 'Contact Number'));

    updateRecordIndexes_(master.length - 1, record, woIndex, scIndex, serviceIndex);
  }
}

function processKproRows_(values, header, master, woIndex, scIndex, serviceIndex) {
  for (let i = 1; i < values.length; i++) {
    const row = values[i];

    const workorder = getCell_(row, header, 'WONUM');
    const scOrder = getCell_(row, header, 'SCORDERNO');
    const serviceNo = getCell_(row, header, 'SERVICENUM');

    if (!workorder && !scOrder && !serviceNo) continue;

    const record = getOrCreateMasterRecord_(master, woIndex, scIndex, serviceIndex, workorder, scOrder, serviceNo);

    record.has_kpro = true;
    record.kpro_rows = (record.kpro_rows || 0) + 1;

    record.workorder_kpro = firstValue_(record.workorder_kpro, workorder);
    record.workorder = firstValue_(record.workorder, workorder);
    record.sc_order = firstValue_(record.sc_order, scOrder);
    record.service_no = firstValue_(record.service_no, serviceNo);

    record.status_kpro = firstValue_(record.status_kpro, getCell_(row, header, 'STATUS'));
    record.customer_name = firstValue_(record.customer_name, getCell_(row, header, 'CUSTOMER_NAME'));
    record.sto = firstValue_(record.sto, getCell_(row, header, 'STO'));
    record.tgl_created = minDate_(record.tgl_created, parseDate_(getCell_(row, header, 'DATECREATED')));
    record.tgl_manja = firstDate_(record.tgl_manja, parseDate_(getCell_(row, header, 'TGL_MANJA')));
    record.product = firstValue_(record.product, getCell_(row, header, 'PRODUCT'));
    record.crm_order_type = firstValue_(record.crm_order_type, getCell_(row, header, 'CRMORDERTYPE'));
    record.owner_group = firstValue_(record.owner_group, getCell_(row, header, 'OWNERGROUP'));
    record.technician_kpro = firstValue_(record.technician_kpro, getCell_(row, header, 'LABORNAME'));
    record.odp_name = firstValue_(record.odp_name, getCell_(row, header, 'ODP_NAME'));
    record.address = firstValue_(record.address, getCell_(row, header, 'CUSTOMER_ADDRESS'));
    record.contact_number = firstValue_(record.contact_number, getCell_(row, header, 'NO_HP'));

    const errorCode = getCell_(row, header, 'ERRORCODE');
    const subErrorCode = getCell_(row, header, 'SUBERRORCODE');
    const memo = getCell_(row, header, 'ENGINEERMEMO');
    record.kendala_kpro = firstValue_(record.kendala_kpro, joinNonBlank_([errorCode, subErrorCode, memo], ' | '));

    updateRecordIndexes_(master.length - 1, record, woIndex, scIndex, serviceIndex);
  }
}

function getOrCreateMasterRecord_(master, woIndex, scIndex, serviceIndex, workorder, scOrder, serviceNo) {
  const woKey = normalizeKey_(workorder);
  const scKey = normalizeKey_(scOrder);
  const serviceKey = normalizeKey_(serviceNo);

  let idx = null;

  if (woKey && woIndex[woKey] !== undefined) idx = woIndex[woKey];
  else if (scKey && scIndex[scKey] !== undefined) idx = scIndex[scKey];
  else if (serviceKey && serviceIndex[serviceKey] !== undefined) idx = serviceIndex[serviceKey];

  if (idx !== null && idx !== undefined) return master[idx];

  const record = {};
  master.push(record);

  const newIndex = master.length - 1;

  if (woKey) woIndex[woKey] = newIndex;
  if (scKey) scIndex[scKey] = newIndex;
  if (serviceKey) serviceIndex[serviceKey] = newIndex;

  return record;
}

function updateRecordIndexes_(idx, record, woIndex, scIndex, serviceIndex) {
  [
    record.workorder,
    record.workorder_bima,
    record.workorder_kpro
  ].forEach(value => {
    const key = normalizeKey_(value);
    if (key) woIndex[key] = idx;
  });

  const scKey = normalizeKey_(record.sc_order);
  if (scKey) scIndex[scKey] = idx;

  const serviceKey = normalizeKey_(record.service_no);
  if (serviceKey) serviceIndex[serviceKey] = idx;
}

function finalizeMasterRow_(row) {
  row.source_available = getSourceAvailable_(row);
  row.final_status = getFinalStatus_(row.status_bima, row.status_kpro, row.kendala_kpro);
  row.umur_order = getUmurOrder_(row.tgl_created);
  row.kategori_manja = getKategoriManja_(row.tgl_manja);
  row.validasi = getValidasi_(row);
  row.action = getAction_(row);
}

function getSourceAvailable_(row) {
  if (row.has_bima && row.has_kpro) return 'BIMA+KPRO';
  if (row.has_bima) return 'BIMA ONLY';
  if (row.has_kpro) return 'KPRO ONLY';
  return 'UNKNOWN';
}

function getFinalStatus_(statusBima, statusKpro, kendala) {
  const text = `${statusBima || ''} ${statusKpro || ''} ${kendala || ''}`.toUpperCase();

  if (text.includes('COMPWORK') || text.includes('ACTCOMP') || text.includes('COMPLETE')) {
    return 'SELESAI / PS';
  }

  if (text.includes('CANCLWORK') || text.includes('CANCEL')) {
    return 'CANCEL';
  }

  if (text.includes('WORKFAIL') || text.includes('KENDALA') || String(kendala || '').trim() !== '') {
    return 'KENDALA';
  }

  if (text.includes('STARTWORK') || text.includes('INPROGRESS') || text.includes('PROGRESS') || text.includes('PROGRES')) {
    return 'PROGRES / STARTWORK';
  }

  if (statusKpro) return statusKpro;
  if (statusBima) return statusBima;

  return 'PERLU CEK';
}

function getUmurOrder_(dateValue) {
  const date = parseDate_(dateValue);
  if (!date) return '';

  const today = startOfDay_(new Date());
  const created = startOfDay_(date);

  return Math.floor((today - created) / 86400000);
}

function getKategoriManja_(dateValue) {
  const date = parseDate_(dateValue);
  if (!date) return 'TGL MANJA KOSONG';

  const today = startOfDay_(new Date());
  const manja = startOfDay_(date);
  const diff = Math.floor((manja - today) / 86400000);

  if (diff < 0) return 'LEWAT MANJA';
  if (diff === 0) return 'MANJA HI';
  if (diff === 1) return 'MANJA +';
  if (diff === 2) return 'MANJA ++';

  return 'MANJA +++';
}

function getValidasi_(row) {
  if (!row.workorder && !row.sc_order && !row.service_no) return 'TIDAK VALID - KEY KOSONG';
  if (!row.sto) return 'PERLU CEK - STO KOSONG';
  if (!row.status_bima && !row.status_kpro) return 'PERLU CEK - STATUS KOSONG';
  return 'VALID';
}

function getAction_(row) {
  if (row.final_status === 'SELESAI / PS') return 'Validasi PS / close monitoring';
  if (row.final_status === 'CANCEL') return 'Cek alasan cancel/revoke';
  if (row.final_status === 'KENDALA') return 'Follow up kendala teknis/lapangan';
  if (row.kategori_manja === 'LEWAT MANJA') return 'Prioritas follow up: lewat manja';
  if (row.source_available === 'BIMA ONLY') return 'Cek belum masuk KPRO / belum sinkron';
  if (row.source_available === 'KPRO ONLY') return 'Cek sinkronisasi BIMA/WFM';
  if (row.final_status === 'PROGRES / STARTWORK') return 'Pantau progres teknisi';
  return 'Monitoring';
}

function formatMasterSheet_(sheet, colCount) {
  const safeColCount = Math.min(colCount, sheet.getMaxColumns());

  sheet.setFrozenRows(1);

  sheet.getRange(1, 1, 1, safeColCount)
    .setBackground('#073B46')
    .setFontColor('#FFFFFF')
    .setFontWeight('bold')
    .setHorizontalAlignment('center')
    .setVerticalAlignment('middle');

  const existingFilter = sheet.getFilter();
  if (existingFilter) {
    existingFilter.remove();
  }

  for (let c = 1; c <= safeColCount; c++) {
    sheet.setColumnWidth(c, 135);
  }

  const wideColumns = [1, 4, 6, 12, 13, 17, 21, 22, 23, 25];
  wideColumns.forEach(col => {
    if (col <= safeColCount) {
      sheet.setColumnWidth(col, 190);
    }
  });
}

function buildDashboardHsa_() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  const master = ss.getSheetByName(SA_CONFIG.masterSheet);

  if (!master) {
    throw new Error('Sheet MASTER WO ANALYSIS belum ditemukan. Jalankan runBuildMasterWoAnalysis dulu.');
  }

  enrichMasterFilterColumns_(ss, master);

  const filterSheet = getOrCreateSheet_(ss, 'DASHBOARD FILTERED');
  const refSheet = getOrCreateSheet_(ss, 'DASHBOARD REF');

  buildDashboardRef_(master, refSheet);
  buildDashboardFiltered_(filterSheet, master);

  let sheet = ss.getSheetByName(SA_CONFIG.dashboardSheet);
  if (!sheet) {
    sheet = ss.insertSheet(SA_CONFIG.dashboardSheet);
  }

  let oldValues = {
    serviceArea: 'ALL',
    reStart: new Date(2026, 0, 1),
    reEnd: new Date(),
    product: 'ALL',
    statusBima: 'ALL',
    crmBima: 'ALL',
    psStart: '',
    psEnd: ''
  };

  try {
    oldValues = {
      serviceArea: sheet.getRange('B3').getValue() || 'ALL',
      reStart: sheet.getRange('D3').getValue() || new Date(2026, 0, 1),
      reEnd: sheet.getRange('F3').getValue() || new Date(),
      product: sheet.getRange('H3').getValue() || 'ALL',
      statusBima: sheet.getRange('J3').getValue() || 'ALL',
      crmBima: sheet.getRange('B4').getValue() || 'ALL',
      psStart: sheet.getRange('D4').getValue() || '',
      psEnd: sheet.getRange('F4').getValue() || ''
    };
  } catch (err) {
    Logger.log('Filter lama belum tersedia: ' + err);
  }

  removeAllCharts_(sheet);
  sheet.getRange('A1:J80').breakApart();
  sheet.clearContents();
  sheet.clearFormats();
  sheet.getRange('A1:J80').clearDataValidations();
  sheet.clearConditionalFormatRules();
  sheet.setHiddenGridlines(true);
  sheet.setTabColor('#00A6B4');

  sheet.setColumnWidths(1, 10, 120);
  sheet.setRowHeights(1, 80, 28);

  sheet.getRange('A1:J1')
    .merge()
    .setValue('DASHBOARD HSA PALANGKARAYA - MASTER WO ANALYSIS')
    .setBackground('#061B2A')
    .setFontColor('#FFFFFF')
    .setFontWeight('bold')
    .setFontSize(17)
    .setHorizontalAlignment('center')
    .setVerticalAlignment('middle');

  sheet.getRange('A2:J2')
    .merge()
    .setFormula('="Last Refresh: "&TEXT(NOW(),"dd mmm yyyy HH:mm:ss")&"  |  Filter aktif membaca DASHBOARD FILTERED"')
    .setBackground('#0B2F3A')
    .setFontColor('#B7E9F4')
    .setFontWeight('bold')
    .setHorizontalAlignment('center');

  sheet.getRange('A3').setValue('SERVICE AREA');
  sheet.getRange('C3').setValue('TANGGAL RE START');
  sheet.getRange('E3').setValue('TANGGAL RE END');
  sheet.getRange('G3').setValue('PRODUCT NAME');
  sheet.getRange('I3').setValue('STATUS BIMA');

  sheet.getRange('A4').setValue('CRM BIMA');
  sheet.getRange('C4').setValue('TANGGAL PS START');
  sheet.getRange('E4').setValue('TANGGAL PS END');
  sheet.getRange('G4:J4').merge().setValue('Kosongkan Tanggal PS jika tidak ingin filter PS');

  sheet.getRange('A3:J4')
    .setBackground('#102B3A')
    .setFontColor('#FFFFFF')
    .setFontWeight('bold')
    .setVerticalAlignment('middle');

  sheet.getRange('B3').setValue(oldValues.serviceArea);
  sheet.getRange('D3').setValue(oldValues.reStart);
  sheet.getRange('F3').setValue(oldValues.reEnd);
  sheet.getRange('H3').setValue(oldValues.product);
  sheet.getRange('J3').setValue(oldValues.statusBima);
  sheet.getRange('B4').setValue(oldValues.crmBima);
  sheet.getRange('D4').setValue(oldValues.psStart);
  sheet.getRange('F4').setValue(oldValues.psEnd);

  sheet.getRange('B3:J4')
    .setBackground('#FFFFFF')
    .setFontColor('#000000')
    .setFontWeight('normal');

  sheet.getRange('D3:F4').setNumberFormat('yyyy-mm-dd');

  setDropdownFromRef_(sheet, 'B3', refSheet, 1);
  setDropdownFromRef_(sheet, 'H3', refSheet, 2);
  setDropdownFromRef_(sheet, 'J3', refSheet, 3);
  setDropdownFromRef_(sheet, 'B4', refSheet, 4);

  sheet.getRange('A3:J4')
    .setBorder(true, true, true, true, true, true, '#00A6B4', SpreadsheetApp.BorderStyle.SOLID);

  writeKpiCard_(sheet, 6, 1, 'TOTAL WO', '=COUNTA(\'DASHBOARD FILTERED\'!A2:A)', 'WO sesuai filter', '#073B46', '0');
  writeKpiCard_(sheet, 6, 3, 'BIMA + KPRO', '=COUNTIF(\'DASHBOARD FILTERED\'!K:K,"BIMA+KPRO")', 'Match dua sumber', '#0B5D68', '0');
  writeKpiCard_(sheet, 6, 5, 'BIMA ONLY', '=COUNTIF(\'DASHBOARD FILTERED\'!K:K,"BIMA ONLY")', 'Ada di BIMA saja', '#73510B', '0');
  writeKpiCard_(sheet, 6, 7, 'KPRO ONLY', '=COUNTIF(\'DASHBOARD FILTERED\'!K:K,"KPRO ONLY")', 'Ada di KPRO saja', '#73510B', '0');
  writeKpiCard_(sheet, 6, 9, 'BELUM SELESAI', '=COUNTIFS(\'DASHBOARD FILTERED\'!J:J,"<>SELESAI / PS",\'DASHBOARD FILTERED\'!J:J,"<>CANCEL",\'DASHBOARD FILTERED\'!A:A,"<>")', 'WO aktif perlu pantau', '#4A1020', '0');

  writeKpiCard_(sheet, 10, 1, 'STARTWORK / PROGRES', '=COUNTIF(\'DASHBOARD FILTERED\'!J:J,"PROGRES / STARTWORK")', 'Sedang berjalan', '#123C69', '0');
  writeKpiCard_(sheet, 10, 3, 'COMPWORK / PS', '=COUNTIF(\'DASHBOARD FILTERED\'!J:J,"SELESAI / PS")', 'Selesai / PS', '#0A6847', '0');
  writeKpiCard_(sheet, 10, 5, 'KENDALA', '=COUNTIF(\'DASHBOARD FILTERED\'!J:J,"KENDALA")', 'Perlu follow up', '#7A1124', '0');
  writeKpiCard_(sheet, 10, 7, 'LEWAT MANJA', '=COUNTIF(\'DASHBOARD FILTERED\'!O:O,"LEWAT MANJA")', 'Prioritas utama', '#7A1124', '0');
  writeKpiCard_(sheet, 10, 9, 'ACH PS', '=IFERROR(COUNTIF(\'DASHBOARD FILTERED\'!J:J,"SELESAI / PS")/COUNTA(\'DASHBOARD FILTERED\'!A2:A),0)', 'PS / Total WO', '#0B5D68', '0.0%');

  styleSectionTitle_(sheet, 'A15:C15', 'WO PER STO');
  styleSectionTitle_(sheet, 'D15:F15', 'TOP TEKNISI PS');
  styleSectionTitle_(sheet, 'G15:J15', 'LEWAT MANJA PER STO');

  sheet.getRange('A16').setFormula(
    '=QUERY(\'DASHBOARD FILTERED\'!A2:J,"select G,count(A) where A is not null and G is not null group by G order by count(A) desc label G \'STO\', count(A) \'TOTAL WO\'",0)'
  );

  sheet.getRange('D16').setFormula(
    '=QUERY({\'DASHBOARD FILTERED\'!U2:U,\'DASHBOARD FILTERED\'!J2:J},"select Col1,count(Col1) where Col1 is not null and Col2=\'SELESAI / PS\' group by Col1 order by count(Col1) desc limit 10 label Col1 \'TEKNISI\', count(Col1) \'PS\'",0)'
  );

  sheet.getRange('G16').setFormula(
    '=QUERY({\'DASHBOARD FILTERED\'!G2:G,\'DASHBOARD FILTERED\'!O2:O},"select Col1,count(Col1) where Col1 is not null and Col2=\'LEWAT MANJA\' group by Col1 order by count(Col1) desc label Col1 \'STO\', count(Col1) \'LEWAT MANJA\'",0)'
  );

  styleSectionTitle_(sheet, 'A33:C33', 'KENDALA PER STO');
  styleSectionTitle_(sheet, 'D33:F33', 'SOURCE AVAILABILITY');
  styleSectionTitle_(sheet, 'G33:J33', 'FINAL STATUS SUMMARY');

  sheet.getRange('A34').setFormula(
    '=QUERY({\'DASHBOARD FILTERED\'!G2:G,\'DASHBOARD FILTERED\'!J2:J},"select Col1,count(Col1) where Col1 is not null and Col2=\'KENDALA\' group by Col1 order by count(Col1) desc label Col1 \'STO\', count(Col1) \'KENDALA\'",0)'
  );

  sheet.getRange('D34').setFormula(
    '=QUERY(\'DASHBOARD FILTERED\'!A2:K,"select K,count(A) where A is not null and K is not null group by K order by count(A) desc label K \'SOURCE\', count(A) \'WO\'",0)'
  );

  sheet.getRange('G34').setFormula(
    '=QUERY(\'DASHBOARD FILTERED\'!A2:J,"select J,count(A) where A is not null and J is not null group by J order by count(A) desc label J \'FINAL STATUS\', count(A) \'WO\'",0)'
  );

  sheet.getRange('A16:J50')
    .setFontSize(10)
    .setVerticalAlignment('middle');

  ['A16:B16', 'D16:E16', 'G16:H16', 'A34:B34', 'D34:E34', 'G34:H34'].forEach(rangeA1 => {
    sheet.getRange(rangeA1)
      .setBackground('#073B46')
      .setFontColor('#FFFFFF')
      .setFontWeight('bold');
  });

  sheet.getRange('A15:J50')
    .setBorder(true, true, true, true, true, true, '#163A47', SpreadsheetApp.BorderStyle.SOLID);

  sheet.setFrozenRows(4);
  sheet.autoResizeColumns(1, 10);

  for (let col = 1; col <= 10; col++) {
    if (sheet.getColumnWidth(col) > 185) {
      sheet.setColumnWidth(col, 185);
    }
  }

  SpreadsheetApp.flush();

  try {
    const chartSto = sheet.newChart()
      .asColumnChart()
      .addRange(sheet.getRange('A16:B27'))
      .setPosition(54, 1, 0, 0)
      .setOption('title', 'WO Per STO')
      .setOption('legend', { position: 'none' })
      .setOption('height', 260)
      .setOption('width', 420)
      .build();

    const chartStatus = sheet.newChart()
      .asPieChart()
      .addRange(sheet.getRange('G34:H42'))
      .setPosition(54, 5, 0, 0)
      .setOption('title', 'Komposisi Final Status')
      .setOption('height', 260)
      .setOption('width', 420)
      .build();

    sheet.insertChart(chartSto);
    sheet.insertChart(chartStatus);
  } catch (err) {
    Logger.log('Chart gagal dibuat: ' + err);
  }

  try {
    filterSheet.hideSheet();
    refSheet.hideSheet();
  } catch (err) {
    Logger.log('Gagal hide helper sheet: ' + err);
  }
}

function writeKpiCard_(sheet, row, col, title, formula, subtitle, bgColor, numberFormat) {
  const titleRange = sheet.getRange(row, col, 1, 2);
  const valueRange = sheet.getRange(row + 1, col, 1, 2);
  const subtitleRange = sheet.getRange(row + 2, col, 1, 2);
  const cardRange = sheet.getRange(row, col, 3, 2);

  titleRange.merge()
    .setValue(title)
    .setBackground(bgColor)
    .setFontColor('#B7E9F4')
    .setFontWeight('bold')
    .setFontSize(10)
    .setHorizontalAlignment('center')
    .setVerticalAlignment('middle');

  valueRange.merge()
    .setFormula(formula)
    .setBackground(bgColor)
    .setFontColor('#FFFFFF')
    .setFontWeight('bold')
    .setFontSize(20)
    .setHorizontalAlignment('center')
    .setVerticalAlignment('middle');

  if (numberFormat) {
    valueRange.setNumberFormat(numberFormat);
  }

  subtitleRange.merge()
    .setValue(subtitle)
    .setBackground(bgColor)
    .setFontColor('#D7EAF0')
    .setFontSize(9)
    .setHorizontalAlignment('center')
    .setVerticalAlignment('middle');

  cardRange.setBorder(true, true, true, true, false, false, '#25596A', SpreadsheetApp.BorderStyle.SOLID_MEDIUM);
}

function styleSectionTitle_(sheet, rangeA1, title) {
  sheet.getRange(rangeA1)
    .merge()
    .setValue(title)
    .setBackground('#061B2A')
    .setFontColor('#FFFFFF')
    .setFontWeight('bold')
    .setFontSize(12)
    .setHorizontalAlignment('center')
    .setVerticalAlignment('middle')
    .setBorder(true, true, true, true, false, false, '#00A6B4', SpreadsheetApp.BorderStyle.SOLID_MEDIUM);
}

function removeAllCharts_(sheet) {
  const charts = sheet.getCharts();
  charts.forEach(chart => sheet.removeChart(chart));
}

function enrichMasterFilterColumns_(ss, master) {
  const values = master.getDataRange().getValues();
  if (values.length < 2) return;

  const headerMap = buildHeaderMap_(values[0]);
  const kproLookup = buildKproExtraLookup_(ss);

  const headers = [
    'SERVICE_AREA',
    'TANGGAL_RE',
    'TANGGAL_PS',
    'PRODUCT_NAME_FILTER',
    'STATUS_BIMA_FILTER',
    'CRM_BIMA_FILTER'
  ];

  const output = [];

  for (let i = 1; i < values.length; i++) {
    const row = values[i];

    const workorder = getCell_(row, headerMap, 'WORKORDER') || getCell_(row, headerMap, 'WORKORDER_KPRO') || getCell_(row, headerMap, 'WORKORDER_BIMA');
    const scOrder = getCell_(row, headerMap, 'SC_ORDER');
    const serviceNo = getCell_(row, headerMap, 'SERVICE_NO');

    const lookup = findKproExtra_(kproLookup, workorder, scOrder, serviceNo);

    const sto = getCell_(row, headerMap, 'STO');
    const serviceArea = getServiceAreaBySto_(sto);

    const tanggalRe = getCell_(row, headerMap, 'TGL_CREATED');
    const tanggalPs = lookup.tanggalPs || '';

    const productName = lookup.productName || getCell_(row, headerMap, 'PRODUCT') || '';
    const statusBima = getCell_(row, headerMap, 'STATUS_BIMA') || '';
    const crmBima = getCell_(row, headerMap, 'CRM_ORDER_TYPE') || '';

    output.push([
      serviceArea,
      tanggalRe,
      tanggalPs,
      productName,
      statusBima,
      crmBima
    ]);
  }

  master.getRange(1, 29, 1, headers.length).setValues([headers]);

  if (output.length > 0) {
    master.getRange(2, 29, output.length, headers.length).setValues(output);
    master.getRange(2, 30, output.length, 2).setNumberFormat('yyyy-mm-dd hh:mm:ss');
  }

  master.getRange(1, 29, 1, headers.length)
    .setBackground('#0B5D68')
    .setFontColor('#FFFFFF')
    .setFontWeight('bold')
    .setHorizontalAlignment('center');
}

function buildKproExtraLookup_(ss) {
  const sheet = ss.getSheetByName(SA_CONFIG.kproSheet);
  const lookup = {};

  if (!sheet) return lookup;

  const values = sheet.getDataRange().getValues();
  if (values.length < 2) return lookup;

  const headerMap = buildHeaderMap_(values[0]);

  for (let i = 1; i < values.length; i++) {
    const row = values[i];

    const wonum = getCell_(row, headerMap, 'WONUM') || getCellByColumnLetter_(row, 'B');
    const scOrder = getCell_(row, headerMap, 'SCORDERNO') || getCellByColumnLetter_(row, 'K');
    const serviceNo = getCell_(row, headerMap, 'SERVICENUM') || getCellByColumnLetter_(row, 'M');

    const tanggalPs = getCellByColumnLetter_(row, 'AH') || getCell_(row, headerMap, 'STATUSDATE');

    // Sesuai request: Product Name dari kolom AK KPRO.
    // Jika hasilnya tidak sesuai, ganti 'AK' menjadi 'AQ'.
    const productName = getCellByColumnLetter_(row, 'AK') || getCell_(row, headerMap, 'PRODUCT') || getCell_(row, headerMap, 'PACKAGE_NAME');

    const data = {
      tanggalPs: tanggalPs,
      productName: productName
    };

    [wonum, scOrder, serviceNo].forEach(keyValue => {
      const key = normalizeKey_(keyValue);
      if (key && !lookup[key]) {
        lookup[key] = data;
      }
    });
  }

  return lookup;
}

function findKproExtra_(lookup, workorder, scOrder, serviceNo) {
  const keys = [
    normalizeKey_(workorder),
    normalizeKey_(scOrder),
    normalizeKey_(serviceNo)
  ];

  for (const key of keys) {
    if (key && lookup[key]) return lookup[key];
  }

  return {
    tanggalPs: '',
    productName: ''
  };
}

function getServiceAreaBySto_(sto) {
  const normalized = String(sto || '').trim().toUpperCase();
  const saPalangkaraya = ['PLK', 'PYM', 'KKN', 'KRI', 'KSO'];

  if (saPalangkaraya.indexOf(normalized) !== -1) {
    return 'SA PALANGKARAYA';
  }

  if (normalized) {
    return 'SA MUARA TEWEH';
  }

  return 'STO KOSONG';
}

function buildDashboardRef_(master, refSheet) {
  refSheet.clearContents();
  refSheet.clearFormats();

  refSheet.getRange(1, 1, 1, 4).setValues([[
    'SERVICE_AREA',
    'PRODUCT_NAME',
    'STATUS_BIMA',
    'CRM_BIMA'
  ]]);

  const serviceAreas = ['ALL', 'SA PALANGKARAYA', 'SA MUARA TEWEH', 'STO KOSONG'];
  const products = ['ALL'].concat(getUniqueColumnValues_(master, 32));
  const statusBima = ['ALL'].concat(getUniqueColumnValues_(master, 33));
  const crmBima = ['ALL'].concat(getUniqueColumnValues_(master, 34));

  writeListToColumn_(refSheet, 2, 1, serviceAreas);
  writeListToColumn_(refSheet, 2, 2, products);
  writeListToColumn_(refSheet, 2, 3, statusBima);
  writeListToColumn_(refSheet, 2, 4, crmBima);

  refSheet.autoResizeColumns(1, 4);
}

function buildDashboardFiltered_(filterSheet, master) {
  filterSheet.clearContents();
  filterSheet.clearFormats();

  const headers = master.getRange(1, 1, 1, 34).getValues();
  filterSheet.getRange(1, 1, 1, 34).setValues(headers);

  const formula =
    '=IFERROR(FILTER(\'MASTER WO ANALYSIS\'!A2:AH100000,' +
    '\'MASTER WO ANALYSIS\'!A2:A100000<>"",' +
    '((' + '\'DASHBOARD HSA\'!$B$3="ALL")+(' + '\'MASTER WO ANALYSIS\'!AC2:AC100000=\'DASHBOARD HSA\'!$B$3))>0,' +
    '((' + '\'DASHBOARD HSA\'!$H$3="ALL")+(' + '\'MASTER WO ANALYSIS\'!AF2:AF100000=\'DASHBOARD HSA\'!$H$3))>0,' +
    '((' + '\'DASHBOARD HSA\'!$J$3="ALL")+(' + '\'MASTER WO ANALYSIS\'!AG2:AG100000=\'DASHBOARD HSA\'!$J$3))>0,' +
    '((' + '\'DASHBOARD HSA\'!$B$4="ALL")+(' + '\'MASTER WO ANALYSIS\'!AH2:AH100000=\'DASHBOARD HSA\'!$B$4))>0,' +
    '((' + '\'DASHBOARD HSA\'!$D$3="")+(' + '\'MASTER WO ANALYSIS\'!AD2:AD100000>=\'DASHBOARD HSA\'!$D$3))>0,' +
    '((' + '\'DASHBOARD HSA\'!$F$3="")+(' + '\'MASTER WO ANALYSIS\'!AD2:AD100000<=\'DASHBOARD HSA\'!$F$3))>0,' +
    '((' + '\'DASHBOARD HSA\'!$D$4="")+(' + '\'MASTER WO ANALYSIS\'!AE2:AE100000>=\'DASHBOARD HSA\'!$D$4))>0,' +
    '((' + '\'DASHBOARD HSA\'!$F$4="")+(' + '\'MASTER WO ANALYSIS\'!AE2:AE100000<=\'DASHBOARD HSA\'!$F$4))>0' +
    '),"")';

  filterSheet.getRange('A2').setFormula(formula);

  filterSheet.getRange(1, 1, 1, 34)
    .setBackground('#073B46')
    .setFontColor('#FFFFFF')
    .setFontWeight('bold');
}

function getUniqueColumnValues_(sheet, columnNumber) {
  const lastRow = sheet.getLastRow();
  if (lastRow < 2) return [];

  const values = sheet.getRange(2, columnNumber, lastRow - 1, 1)
    .getValues()
    .flat()
    .map(value => String(value || '').trim())
    .filter(value => value !== '');

  const unique = Array.from(new Set(values));
  unique.sort();

  return unique;
}

function writeListToColumn_(sheet, startRow, col, values) {
  if (!values || values.length === 0) return;

  const output = values.map(value => [value]);
  sheet.getRange(startRow, col, output.length, 1).setValues(output);
}

function setDropdownFromRef_(dashboardSheet, cellA1, refSheet, refColumn) {
  const lastRow = refSheet.getLastRow();
  if (lastRow < 2) return;

  const values = refSheet.getRange(2, refColumn, lastRow - 1, 1).getValues();
  let count = 0;

  for (let i = 0; i < values.length; i++) {
    if (String(values[i][0] || '').trim() !== '') count++;
  }

  if (count <= 0) return;

  const sourceRange = refSheet.getRange(2, refColumn, count, 1);
  const rule = SpreadsheetApp.newDataValidation()
    .requireValueInRange(sourceRange, true)
    .setAllowInvalid(false)
    .build();

  dashboardSheet.getRange(cellA1).setDataValidation(rule);
}

function getCell_(row, headerMap, headerName) {
  const key = normalizeHeader_(headerName);
  const idx = headerMap[key];

  if (idx === undefined || idx === null) return '';

  return row[idx];
}

function buildHeaderMap_(headerRow) {
  const map = {};
  headerRow.forEach((name, index) => {
    const key = normalizeHeader_(name);
    if (key) map[key] = index;
  });
  return map;
}

function normalizeHeader_(value) {
  return String(value || '')
    .trim()
    .toUpperCase()
    .replace(/\s+/g, ' ');
}

function normalizeKey_(value) {
  return String(value || '')
    .trim()
    .toUpperCase();
}

function firstValue_(currentValue, newValue) {
  if (currentValue !== undefined && currentValue !== null && String(currentValue).trim() !== '') {
    return currentValue;
  }

  if (newValue === undefined || newValue === null) return '';

  return newValue;
}

function firstDate_(currentValue, newValue) {
  if (parseDate_(currentValue)) return currentValue;
  return parseDate_(newValue) || '';
}

function minDate_(currentValue, newValue) {
  const currentDate = parseDate_(currentValue);
  const newDate = parseDate_(newValue);

  if (!currentDate) return newDate || '';
  if (!newDate) return currentDate || '';

  return currentDate <= newDate ? currentDate : newDate;
}

function parseDate_(value) {
  if (!value) return null;

  if (Object.prototype.toString.call(value) === '[object Date]' && !isNaN(value.getTime())) {
    return value;
  }

  if (typeof value === 'number') {
    return new Date(Math.round((value - 25569) * 86400 * 1000));
  }

  const text = String(value).trim();
  if (!text) return null;

  const isoText = text.replace(' ', 'T');
  const isoDate = new Date(isoText);
  if (!isNaN(isoDate.getTime())) return isoDate;

  const dmY = text.match(/^(\d{1,2})\/(\d{1,2})\/(\d{4})/);
  if (dmY) {
    return new Date(Number(dmY[3]), Number(dmY[2]) - 1, Number(dmY[1]));
  }

  return null;
}

function startOfDay_(date) {
  return new Date(date.getFullYear(), date.getMonth(), date.getDate());
}

function joinNonBlank_(values, separator) {
  return values
    .map(value => String(value || '').trim())
    .filter(value => value !== '')
    .join(separator);
}

function getCellByColumnLetter_(row, columnLetter) {
  const index = columnLetterToIndex_(columnLetter);
  return row[index] || '';
}

function columnLetterToIndex_(letter) {
  let column = 0;
  const text = String(letter || '').toUpperCase().trim();

  for (let i = 0; i < text.length; i++) {
    column = column * 26 + (text.charCodeAt(i) - 64);
  }

  return column - 1;
}

function getOrCreateSheet_(ss, sheetName) {
  let sheet = ss.getSheetByName(sheetName);

  if (!sheet) {
    sheet = ss.insertSheet(sheetName);
  }

  return sheet;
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

  const size = chunkSize || 200;
  const maxRetry = 5;

  for (let i = 0; i < rows.length; i += size) {
    const chunk = rows.slice(i, i + size);
    let success = false;

    for (let attempt = 1; attempt <= maxRetry; attempt++) {
      try {
        sheet
          .getRange(startRow + i, startCol, chunk.length, colCount)
          .setValues(chunk);

        SpreadsheetApp.flush();
        Utilities.sleep(800);

        success = true;
        break;
      } catch (err) {
        Logger.log(
          'Gagal tulis chunk row ' +
          (startRow + i) +
          ' sampai ' +
          (startRow + i + chunk.length - 1) +
          ' attempt ' +
          attempt +
          ': ' +
          err
        );

        Utilities.sleep(2000 * attempt);

        if (attempt === maxRetry) {
          throw err;
        }
      }
    }

    if (!success) {
      throw new Error('Gagal menulis chunk mulai row ' + (startRow + i));
    }
  }
}

/* ===== GABUNG BIMA KPRO REVISION 2026-06-21 ===== */

const GABUNG_BIMA_KPRO_CONFIG = {
  bimaSheetName: 'DOWNLOAD BIMA',
  kproSheetName: 'DOWNLOAD KPRO',
  outputSheetName: 'GABUNG BIMA KPRO',
  outputSpreadsheetName: 'GABUNG BIMA KPRO - OUTPUT',
  outputSpreadsheetPropertyKey: 'GABUNG_BIMA_KPRO_OUTPUT_SPREADSHEET_ID',
  statePropertyKey: 'GABUNG_BIMA_KPRO_STATE',
  resumeHandlerName: 'runGabungBimaKproResume',
  headerRow: 1,
  dataStartRow: 2,
  readChunkSize: 500,
  writeChunkSize: 250,
  maxRunMillis: 240000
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

const GABUNG_ANALYSIS_FIELDS = [
  'STATUS_BIMA',
  'STATUS_KPRO',
  'FINAL_STATUS',
  'SOURCE_AVAILABLE',
  'UMUR_ORDER',
  'KATEGORI_MANJA',
  'ACTION',
  'SERVICE_AREA',
  'TANGGAL_RE',
  'TANGGAL_PS',
  'JAM_RE'
];

function runGabungBimaKpro() {
  const lock = LockService.getScriptLock();
  if (!lock.tryLock(30000)) {
    throw new Error('Proses GABUNG BIMA KPRO masih berjalan. Coba lagi beberapa menit.');
  }

  try {
    startGabungBimaKpro_();
  } finally {
    lock.releaseLock();
  }
}

function runGabungBimaKproResume() {
  const lock = LockService.getScriptLock();
  if (!lock.tryLock(30000)) {
    scheduleGabungBimaKproResume_();
    return;
  }

  try {
    processGabungBimaKproState_();
  } finally {
    lock.releaseLock();
  }
}

function startGabungBimaKpro_() {
  const cfg = GABUNG_BIMA_KPRO_CONFIG;
  const sourceSs = SpreadsheetApp.getActiveSpreadsheet();
  const bimaSheet = sourceSs.getSheetByName(cfg.bimaSheetName);
  const kproSheet = sourceSs.getSheetByName(cfg.kproSheetName);

  if (!bimaSheet) throw new Error('Sheet BIMA tidak ditemukan: ' + cfg.bimaSheetName);
  if (!kproSheet) throw new Error('Sheet KPRO tidak ditemukan: ' + cfg.kproSheetName);

  const bimaHeader = getHeaderRowForGabung_(bimaSheet, cfg.headerRow);
  const kproHeader = getHeaderRowForGabung_(kproSheet, cfg.headerRow);
  const outputHeaders = buildGabungHeaders_(bimaHeader, kproHeader);
  const outputSs = getOrCreateGabungOutputSpreadsheet_(sourceSs);
  const outputSheet = getOrCreateGabungOutputSheet_(outputSs, cfg.outputSheetName);

  clearGabungBimaKproResumeTriggers_();
  resetGabungOutputSheet_(outputSheet, outputHeaders.length);
  outputSheet.getRange(1, 1, 1, outputHeaders.length).setValues([outputHeaders]);

  const state = {
    phase: 'BIMA',
    nextSourceRow: cfg.dataStartRow,
    nextOutputRow: 2,
    outputSpreadsheetId: outputSs.getId(),
    outputSheetName: cfg.outputSheetName,
    colCount: outputHeaders.length,
    sourceSpreadsheetId: sourceSs.getId(),
    startedAt: new Date().toISOString()
  };

  saveGabungBimaKproState_(state);
  processGabungBimaKproState_();
}

function buildGabungBimaKpro_() {
  startGabungBimaKpro_();
}

function processGabungBimaKproState_() {
  const cfg = GABUNG_BIMA_KPRO_CONFIG;
  const started = Date.now();
  const state = loadGabungBimaKproState_();
  if (!state) {
    throw new Error('State GABUNG BIMA KPRO tidak ditemukan. Jalankan runGabungBimaKpro dari awal.');
  }

  const sourceSs = SpreadsheetApp.openById(state.sourceSpreadsheetId);
  const outputSs = SpreadsheetApp.openById(state.outputSpreadsheetId);
  const outputSheet = getOrCreateGabungOutputSheet_(outputSs, state.outputSheetName);
  const sourceAvailabilityLookup = buildGabungSourceAvailabilityLookup_(sourceSs);

  while (Date.now() - started < cfg.maxRunMillis) {
    const sourceSheetName = state.phase === 'BIMA' ? cfg.bimaSheetName : cfg.kproSheetName;
    const sourceSheet = sourceSs.getSheetByName(sourceSheetName);
    if (!sourceSheet) throw new Error('Sheet tidak ditemukan: ' + sourceSheetName);

    const lastRow = sourceSheet.getLastRow();
    const lastCol = sourceSheet.getLastColumn();

    if (lastRow < cfg.dataStartRow || state.nextSourceRow > lastRow) {
      if (state.phase === 'BIMA') {
        state.phase = 'KPRO';
        state.nextSourceRow = cfg.dataStartRow;
        saveGabungBimaKproState_(state);
        continue;
      }

      finishGabungBimaKpro_(sourceSs, outputSs, outputSheet, state);
      return;
    }

    const numRows = Math.min(cfg.readChunkSize, lastRow - state.nextSourceRow + 1);
    const values = sourceSheet.getRange(state.nextSourceRow, 1, numRows, lastCol).getValues();
    const sourceHeader = buildHeaderMap_(getHeaderRowForGabung_(sourceSheet, cfg.headerRow));
    const mappedRows = [];

    values.forEach(function(sourceRow) {
      if (isBlankRowForGabung_(sourceRow)) return;
      if (state.phase === 'BIMA') {
        mappedRows.push(mapBimaRowForGabung_(sourceRow, state.colCount, sourceHeader, sourceAvailabilityLookup));
      } else {
        mappedRows.push(mapKproRowForGabung_(sourceRow, state.colCount, sourceHeader, sourceAvailabilityLookup));
      }
    });

    if (mappedRows.length > 0) {
      writeRowsInChunksForGabung_(
        outputSheet,
        state.nextOutputRow,
        1,
        mappedRows,
        state.colCount,
        cfg.writeChunkSize
      );
      state.nextOutputRow += mappedRows.length;
    }

    state.nextSourceRow += numRows;
    state.updatedAt = new Date().toISOString();
    saveGabungBimaKproState_(state);
  }

  scheduleGabungBimaKproResume_();
  SpreadsheetApp.getActive().toast(
    'GABUNG masih diproses. Lanjut otomatis dari ' + state.phase + ' row ' + state.nextSourceRow + '.',
    'SA Automation',
    8
  );
}

function finishGabungBimaKpro_(sourceSs, outputSs, outputSheet, state) {
  trimGabungOutputSheet_(outputSheet, Math.max(state.nextOutputRow - 1, 2), state.colCount);
  formatGabungBimaKproSheet_(outputSheet, state.colCount);
  writeGabungOutputLink_(sourceSs, outputSs);
  clearGabungBimaKproState_();
  clearGabungBimaKproResumeTriggers_();

  Logger.log('GABUNG BIMA KPRO selesai. Output: ' + outputSs.getUrl());
  SpreadsheetApp.getActive().toast('GABUNG selesai. Link output ada di sheet GABUNG BIMA KPRO LINK.', 'SA Automation', 8);
  SpreadsheetApp.flush();
}

function loadGabungBimaKproState_() {
  const raw = PropertiesService.getDocumentProperties().getProperty(GABUNG_BIMA_KPRO_CONFIG.statePropertyKey);
  return raw ? JSON.parse(raw) : null;
}

function saveGabungBimaKproState_(state) {
  PropertiesService.getDocumentProperties().setProperty(
    GABUNG_BIMA_KPRO_CONFIG.statePropertyKey,
    JSON.stringify(state)
  );
}

function clearGabungBimaKproState_() {
  PropertiesService.getDocumentProperties().deleteProperty(GABUNG_BIMA_KPRO_CONFIG.statePropertyKey);
}

function scheduleGabungBimaKproResume_() {
  clearGabungBimaKproResumeTriggers_();
  ScriptApp.newTrigger(GABUNG_BIMA_KPRO_CONFIG.resumeHandlerName)
    .timeBased()
    .after(60 * 1000)
    .create();
}

function clearGabungBimaKproResumeTriggers_() {
  ScriptApp.getProjectTriggers().forEach(function(trigger) {
    if (trigger.getHandlerFunction() === GABUNG_BIMA_KPRO_CONFIG.resumeHandlerName) {
      ScriptApp.deleteTrigger(trigger);
    }
  });
}

function getOrCreateGabungOutputSpreadsheet_(sourceSs) {
  const cfg = GABUNG_BIMA_KPRO_CONFIG;
  const props = PropertiesService.getDocumentProperties();
  const existingId = props.getProperty(cfg.outputSpreadsheetPropertyKey);

  if (existingId) {
    try {
      return SpreadsheetApp.openById(existingId);
    } catch (err) {
      Logger.log('Output spreadsheet lama tidak bisa dibuka, buat baru: ' + err);
    }
  }

  const outputSs = SpreadsheetApp.create(cfg.outputSpreadsheetName);
  props.setProperty(cfg.outputSpreadsheetPropertyKey, outputSs.getId());

  try {
    const sourceFile = DriveApp.getFileById(sourceSs.getId());
    const parents = sourceFile.getParents();
    if (parents.hasNext()) {
      const folder = parents.next();
      const outputFile = DriveApp.getFileById(outputSs.getId());
      folder.addFile(outputFile);
      DriveApp.getRootFolder().removeFile(outputFile);
    }
  } catch (err) {
    Logger.log('Output spreadsheet dibuat, tetapi tidak bisa dipindah ke folder sumber: ' + err);
  }

  return outputSs;
}

function getOrCreateGabungOutputSheet_(ss, sheetName) {
  let sheet = ss.getSheetByName(sheetName);
  if (sheet) return sheet;

  const sheets = ss.getSheets();
  if (sheets.length === 1 && sheets[0].getLastRow() === 0) {
    sheets[0].setName(sheetName);
    return sheets[0];
  }

  return ss.insertSheet(sheetName);
}

function writeGabungOutputLink_(sourceSs, outputSs) {
  const sheetName = 'GABUNG BIMA KPRO LINK';
  let sheet = sourceSs.getSheetByName(sheetName);
  if (!sheet) sheet = sourceSs.insertSheet(sheetName);

  sheet.clearContents();
  sheet.getRange('A1').setValue('OUTPUT GABUNG BIMA KPRO');
  sheet.getRange('A2').setFormula('=HYPERLINK("' + outputSs.getUrl() + '","Buka hasil GABUNG BIMA KPRO")');
  sheet.getRange('A3').setValue('Last refresh');
  sheet.getRange('B3').setValue(new Date());
  sheet.getRange('A1:B1').setFontWeight('bold').setBackground('#17365d').setFontColor('#ffffff');
  sheet.autoResizeColumns(1, 2);
}

function resetGabungOutputSheet_(sheet, colCount) {
  const filter = sheet.getFilter();
  if (filter) filter.remove();

  const requiredRows = Math.max(sheet.getLastRow(), 2);
  ensureSheetSizeForGabung_(sheet, requiredRows, colCount);
  sheet.getRange(1, 1, requiredRows, colCount).clearContent();
}

function streamBimaRowsToGabung_(sourceSheet, outputSheet, nextRow, colCount) {
  const cfg = GABUNG_BIMA_KPRO_CONFIG;
  const lastRow = sourceSheet.getLastRow();
  const lastCol = sourceSheet.getLastColumn();
  if (lastRow < cfg.dataStartRow || lastCol < 1) return nextRow;

  for (let start = cfg.dataStartRow; start <= lastRow; start += cfg.readChunkSize) {
    const numRows = Math.min(cfg.readChunkSize, lastRow - start + 1);
    const values = sourceSheet.getRange(start, 1, numRows, lastCol).getValues();
    const rows = [];

    values.forEach(function(sourceRow) {
      if (isBlankRowForGabung_(sourceRow)) return;
      rows.push(mapBimaRowForGabung_(sourceRow, colCount));
    });

    if (rows.length > 0) {
      writeRowsInChunksForGabung_(outputSheet, nextRow, 1, rows, colCount, cfg.writeChunkSize);
      nextRow += rows.length;
    }
  }

  return nextRow;
}

function streamKproRowsToGabung_(sourceSheet, outputSheet, nextRow, colCount) {
  const cfg = GABUNG_BIMA_KPRO_CONFIG;
  const lastRow = sourceSheet.getLastRow();
  const lastCol = sourceSheet.getLastColumn();
  if (lastRow < cfg.dataStartRow || lastCol < 1) return nextRow;

  for (let start = cfg.dataStartRow; start <= lastRow; start += cfg.readChunkSize) {
    const numRows = Math.min(cfg.readChunkSize, lastRow - start + 1);
    const values = sourceSheet.getRange(start, 1, numRows, lastCol).getValues();
    const rows = [];

    values.forEach(function(sourceRow) {
      if (isBlankRowForGabung_(sourceRow)) return;
      rows.push(mapKproRowForGabung_(sourceRow, colCount));
    });

    if (rows.length > 0) {
      writeRowsInChunksForGabung_(outputSheet, nextRow, 1, rows, colCount, cfg.writeChunkSize);
      nextRow += rows.length;
    }
  }

  return nextRow;
}

function mapBimaRowForGabung_(sourceRow, colCount, sourceHeader, sourceAvailabilityLookup) {
  const out = new Array(colCount).fill('');
  GABUNG_MAIN_MAP.forEach(function(map, index) {
    const bimaIndex = columnLetterToIndexForGabung_(map.bima);
    out[index] = bimaIndex >= 0 ? sourceRow[bimaIndex] || '' : '';
  });
  appendGabungAnalysisForBima_(out, sourceRow, sourceHeader, sourceAvailabilityLookup);
  return out;
}

function mapKproRowForGabung_(sourceRow, colCount, sourceHeader, sourceAvailabilityLookup) {
  const out = new Array(colCount).fill('');
  const extraStartIndex = GABUNG_MAIN_MAP.length;

  GABUNG_MAIN_MAP.forEach(function(map, index) {
    const kproIndex = columnLetterToIndexForGabung_(map.kpro);
    out[index] = kproIndex >= 0 ? sourceRow[kproIndex] || '' : '';
  });

  GABUNG_KPRO_EXTRA_COLS.forEach(function(letter, offset) {
    const kproIndex = columnLetterToIndexForGabung_(letter);
    out[extraStartIndex + offset] = kproIndex >= 0 ? sourceRow[kproIndex] || '' : '';
  });

  appendGabungAnalysisForKpro_(out, sourceRow, sourceHeader, sourceAvailabilityLookup);
  return out;
}

function appendGabungAnalysisForBima_(out, sourceRow, sourceHeader, sourceAvailabilityLookup) {
  const statusBima = getCell_(sourceRow, sourceHeader, 'Status') || '';
  const statusKpro = '';
  const tglRe = parseDate_(getCell_(sourceRow, sourceHeader, 'Date Created'));
  const tglPs = '';
  const tglManja = parseDate_(getCell_(sourceRow, sourceHeader, 'Booking Date'));
  const sto = getGabungBimaSto_(sourceRow, sourceHeader);
  const sourceAvailable = getGabungSourceAvailable_(sourceAvailabilityLookup, sourceRow, sourceHeader, 'BIMA');
  const rowInfo = {
    status_bima: statusBima,
    status_kpro: statusKpro,
    kendala_kpro: '',
    tgl_created: tglRe,
    tgl_manja: tglManja,
    sto: sto,
    source_available: sourceAvailable
  };
  rowInfo.final_status = getFinalStatus_(rowInfo.status_bima, rowInfo.status_kpro, rowInfo.kendala_kpro);
  rowInfo.umur_order = getUmurOrder_(rowInfo.tgl_created);
  rowInfo.kategori_manja = getKategoriManja_(rowInfo.tgl_manja);
  rowInfo.action = getAction_(rowInfo);

  setGabungAnalysisValues_(out, {
    STATUS_BIMA: statusBima,
    STATUS_KPRO: statusKpro,
    FINAL_STATUS: rowInfo.final_status,
    SOURCE_AVAILABLE: sourceAvailable,
    UMUR_ORDER: rowInfo.umur_order,
    KATEGORI_MANJA: rowInfo.kategori_manja,
    ACTION: rowInfo.action,
    SERVICE_AREA: getServiceAreaBySto_(sto),
    TANGGAL_RE: tglRe || '',
    TANGGAL_PS: tglPs,
    JAM_RE: getJamRe_(tglRe)
  });
}

function appendGabungAnalysisForKpro_(out, sourceRow, sourceHeader, sourceAvailabilityLookup) {
  const statusBima = '';
  const statusKpro = getCell_(sourceRow, sourceHeader, 'STATUS') || '';
  const tglRe = parseDate_(getCell_(sourceRow, sourceHeader, 'DATECREATED')) ||
    parseDate_(getCell_(sourceRow, sourceHeader, 'TGL RE')) ||
    parseDate_(getCellByColumnLetter_(sourceRow, 'P'));
  const tglPs = parseDate_(getCellByColumnLetter_(sourceRow, 'AH')) ||
    parseDate_(getCell_(sourceRow, sourceHeader, 'STATUSDATE'));
  const tglManja = parseDate_(getCell_(sourceRow, sourceHeader, 'TGL_MANJA')) ||
    parseDate_(getCell_(sourceRow, sourceHeader, 'TGL MANJA'));
  const sto = getGabungKproSto_(sourceRow, sourceHeader);
  const kendalaKpro = joinNonBlank_([
    getCell_(sourceRow, sourceHeader, 'ERRORCODE'),
    getCell_(sourceRow, sourceHeader, 'SUBERRORCODE'),
    getCell_(sourceRow, sourceHeader, 'ENGINEERMEMO')
  ], ' | ');
  const sourceAvailable = getGabungSourceAvailable_(sourceAvailabilityLookup, sourceRow, sourceHeader, 'KPRO');
  const rowInfo = {
    status_bima: statusBima,
    status_kpro: statusKpro,
    kendala_kpro: kendalaKpro,
    tgl_created: tglRe,
    tgl_manja: tglManja,
    sto: sto,
    source_available: sourceAvailable
  };
  rowInfo.final_status = getFinalStatus_(rowInfo.status_bima, rowInfo.status_kpro, rowInfo.kendala_kpro);
  rowInfo.umur_order = getUmurOrder_(rowInfo.tgl_created);
  rowInfo.kategori_manja = getKategoriManja_(rowInfo.tgl_manja);
  rowInfo.action = getAction_(rowInfo);

  setGabungAnalysisValues_(out, {
    STATUS_BIMA: statusBima,
    STATUS_KPRO: statusKpro,
    FINAL_STATUS: rowInfo.final_status,
    SOURCE_AVAILABLE: sourceAvailable,
    UMUR_ORDER: rowInfo.umur_order,
    KATEGORI_MANJA: rowInfo.kategori_manja,
    ACTION: rowInfo.action,
    SERVICE_AREA: getServiceAreaBySto_(sto),
    TANGGAL_RE: tglRe || '',
    TANGGAL_PS: tglPs || '',
    JAM_RE: getJamRe_(tglRe)
  });
}

function setGabungAnalysisValues_(out, values) {
  Object.keys(values).forEach(function(header) {
    const index = getGabungAnalysisIndex_(header);
    if (index >= 0) out[index] = values[header];
  });
}

function getGabungBimaSto_(sourceRow, sourceHeader) {
  if (sourceHeader) {
    return getCell_(sourceRow, sourceHeader, 'STO') ||
      getCell_(sourceRow, sourceHeader, 'STO2');
  }
  return sourceRow[columnLetterToIndexForGabung_('G')] ||
    sourceRow[columnLetterToIndexForGabung_('O')] ||
    '';
}

function getGabungKproSto_(sourceRow, sourceHeader) {
  if (sourceHeader) {
    return getCell_(sourceRow, sourceHeader, 'STO2') ||
      getCell_(sourceRow, sourceHeader, 'STO') ||
      getCell_(sourceRow, sourceHeader, 'REGIONAL');
  }
  return sourceRow[columnLetterToIndexForGabung_('G')] || '';
}

function getGabungAnalysisIndex_(header) {
  for (let i = 0; i < GABUNG_ANALYSIS_FIELDS.length; i++) {
    if (GABUNG_ANALYSIS_FIELDS[i] === header) {
      return GABUNG_MAIN_MAP.length + GABUNG_KPRO_EXTRA_COLS.length + i;
    }
  }
  return -1;
}

function getHeaderRowForGabung_(sheet, rowNumber) {
  const lastCol = sheet.getLastColumn();
  if (lastCol < 1) return [];
  return sheet.getRange(rowNumber, 1, 1, lastCol).getValues()[0] || [];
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

  const masterExtraHeaders = GABUNG_ANALYSIS_FIELDS.slice();

  return mainHeaders.concat(extraHeaders).concat(masterExtraHeaders);
}

function buildGabungSourceAvailabilityLookup_(sourceSs) {
  const cfg = GABUNG_BIMA_KPRO_CONFIG;
  const lookup = {};
  const bimaSheet = sourceSs.getSheetByName(cfg.bimaSheetName);
  const kproSheet = sourceSs.getSheetByName(cfg.kproSheetName);

  if (bimaSheet) {
    markGabungSourceKeys_(lookup, bimaSheet, 'BIMA');
  }
  if (kproSheet) {
    markGabungSourceKeys_(lookup, kproSheet, 'KPRO');
  }

  return lookup;
}

function markGabungSourceKeys_(lookup, sheet, sourceType) {
  const cfg = GABUNG_BIMA_KPRO_CONFIG;
  const lastRow = sheet.getLastRow();
  const lastCol = sheet.getLastColumn();
  if (lastRow < cfg.dataStartRow || lastCol < 1) return;

  const header = buildHeaderMap_(getHeaderRowForGabung_(sheet, cfg.headerRow));

  for (let start = cfg.dataStartRow; start <= lastRow; start += cfg.readChunkSize) {
    const numRows = Math.min(cfg.readChunkSize, lastRow - start + 1);
    const values = sheet.getRange(start, 1, numRows, lastCol).getValues();

    values.forEach(function(row) {
      if (isBlankRowForGabung_(row)) return;
      getGabungSourceKeys_(row, header, sourceType).forEach(function(rawKey) {
        const key = normalizeKey_(rawKey);
        if (!key) return;
        if (!lookup[key]) lookup[key] = { bima: false, kpro: false };
        if (sourceType === 'BIMA') lookup[key].bima = true;
        if (sourceType === 'KPRO') lookup[key].kpro = true;
      });
    });
  }
}

function getGabungSourceAvailable_(lookup, sourceRow, sourceHeader, sourceType) {
  const keys = getGabungSourceKeys_(sourceRow, sourceHeader, sourceType);
  let hasBima = sourceType === 'BIMA';
  let hasKpro = sourceType === 'KPRO';

  for (let i = 0; i < keys.length; i++) {
    const key = normalizeKey_(keys[i]);
    const item = key ? lookup[key] : null;
    if (!item) continue;
    hasBima = hasBima || !!item.bima;
    hasKpro = hasKpro || !!item.kpro;
  }

  if (hasBima && hasKpro) return 'BIMA+KPRO';
  if (hasBima) return 'BIMA ONLY';
  if (hasKpro) return 'KPRO ONLY';
  return 'UNKNOWN';
}

function getGabungSourceKeys_(sourceRow, sourceHeader, sourceType) {
  if (sourceType === 'BIMA') {
    return [
      getCell_(sourceRow, sourceHeader, 'Workorder'),
      getCell_(sourceRow, sourceHeader, 'SC Order No/Track ID/CSRM No'),
      getCell_(sourceRow, sourceHeader, 'Service No.')
    ];
  }

  return [
    getCell_(sourceRow, sourceHeader, 'WONUM'),
    getCell_(sourceRow, sourceHeader, 'SCORDERNO'),
    getCell_(sourceRow, sourceHeader, 'SERVICENUM')
  ];
}

function getJamRe_(dateValue) {
  const date = parseDate_(dateValue);
  if (!date) return '';

  const hour = date.getHours();
  if (hour > 0 && hour <= 10) return 'RE PAGI';
  if (hour > 10 && hour <= 15) return 'RE SIANG';
  return 'RE MALAM';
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

function trimGabungOutputSheet_(sheet, requiredRows, requiredCols) {
  ensureSheetSizeForGabung_(sheet, requiredRows, requiredCols);

  const maxRows = sheet.getMaxRows();
  if (maxRows > requiredRows) {
    sheet.deleteRows(requiredRows + 1, maxRows - requiredRows);
  }

  const maxCols = sheet.getMaxColumns();
  if (maxCols > requiredCols) {
    sheet.deleteColumns(requiredCols + 1, maxCols - requiredCols);
  }
}

function writeRowsInChunksForGabung_(sheet, startRow, startCol, rows, colCount, chunkSize) {
  if (!rows || rows.length === 0) return;

  const size = chunkSize || 300;
  const maxRetry = 5;

  for (let i = 0; i < rows.length; i += size) {
    const chunk = rows.slice(i, i + size);

    for (let attempt = 1; attempt <= maxRetry; attempt++) {
      try {
        ensureSheetSizeForGabung_(sheet, startRow + i + chunk.length - 1, colCount);
        sheet.getRange(startRow + i, startCol, chunk.length, colCount).setValues(chunk);
        SpreadsheetApp.flush();
        Utilities.sleep(250);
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

function runAuditMasterGabungColumns() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  const bimaSheet = ss.getSheetByName(SA_CONFIG.bimaSheet);
  const kproSheet = ss.getSheetByName(SA_CONFIG.kproSheet);
  const masterSheet = ss.getSheetByName(SA_CONFIG.masterSheet);

  if (!bimaSheet) throw new Error('Sheet DOWNLOAD BIMA tidak ditemukan.');
  if (!kproSheet) throw new Error('Sheet DOWNLOAD KPRO tidak ditemukan.');

  const bimaHeader = getHeaderRowForGabung_(bimaSheet, 1);
  const kproHeader = getHeaderRowForGabung_(kproSheet, 1);
  const masterHeader = masterSheet ? getHeaderRowForGabung_(masterSheet, 1) : [];

  const rows = [
    ['SECTION', 'OUTPUT_COL', 'SOURCE', 'SOURCE_COL', 'HEADER_NAME', 'NOTE']
  ];

  masterHeader.forEach(function(name, index) {
    if (!name) return;
    rows.push([
      'MASTER WO ANALYSIS',
      columnIndexToLetterForAudit_(index),
      'MASTER',
      columnIndexToLetterForAudit_(index),
      name,
      'Kolom ringkasan hasil join, bukan raw full column.'
    ]);
  });

  rows.push(['', '', '', '', '', '']);

  GABUNG_MAIN_MAP.forEach(function(map) {
    const bimaIndex = columnLetterToIndexForGabung_(map.bima);
    const kproIndex = columnLetterToIndexForGabung_(map.kpro);
    rows.push([
      'GABUNG MAIN',
      map.out,
      'BIMA',
      map.bima || '-',
      bimaIndex >= 0 ? bimaHeader[bimaIndex] || '' : '',
      map.kpro ? 'Dipadankan dengan KPRO ' + map.kpro : 'BIMA only'
    ]);
    rows.push([
      'GABUNG MAIN',
      map.out,
      'KPRO',
      map.kpro || '-',
      kproIndex >= 0 ? kproHeader[kproIndex] || '' : '',
      map.bima ? 'Dipadankan dengan BIMA ' + map.bima : 'KPRO only'
    ]);
  });

  rows.push(['', '', '', '', '', '']);

  GABUNG_KPRO_EXTRA_COLS.forEach(function(letter) {
    const index = columnLetterToIndexForGabung_(letter);
    rows.push([
      'GABUNG KPRO EXTRA',
      '',
      'KPRO',
      letter,
      index >= 0 ? kproHeader[index] || '' : '',
      'Kolom KPRO extra yang tidak masuk MASTER ringkasan.'
    ]);
  });

  rows.push(['', '', '', '', '', '']);

  GABUNG_ANALYSIS_FIELDS.forEach(function(field) {
    rows.push([
      'GABUNG ANALYSIS EXTRA',
      '',
      'GABUNG BIMA KPRO',
      '-',
      field,
      'Kolom analisa dihitung langsung di GABUNG, tanpa baca MASTER WO ANALYSIS.'
    ]);
  });

  const auditSheetName = 'AUDIT MASTER GABUNG';
  let auditSheet = ss.getSheetByName(auditSheetName);
  if (!auditSheet) auditSheet = ss.insertSheet(auditSheetName);

  auditSheet.clearContents();
  ensureSheetSize_(auditSheet, rows.length, rows[0].length);
  auditSheet.getRange(1, 1, rows.length, rows[0].length).setValues(rows);
  auditSheet.setFrozenRows(1);
  auditSheet.getRange(1, 1, 1, rows[0].length)
    .setFontWeight('bold')
    .setBackground('#17365d')
    .setFontColor('#ffffff');
  auditSheet.autoResizeColumns(1, rows[0].length);

  SpreadsheetApp.getActive().toast('Audit selesai: buka sheet AUDIT MASTER GABUNG.', 'SA Automation', 8);
}

function columnIndexToLetterForAudit_(index) {
  let n = index + 1;
  let letter = '';
  while (n > 0) {
    const rem = (n - 1) % 26;
    letter = String.fromCharCode(65 + rem) + letter;
    n = Math.floor((n - 1) / 26);
  }
  return letter;
}
