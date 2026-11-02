const FIXED_FESTIVALS = {
  '01-01': '元旦',
  '02-14': '情人节',
  '03-08': '妇女节',
  '03-12': '植树节',
  '03-15': '消费者权益日',
  '04-01': '愚人节',
  '04-22': '世界地球日',
  '05-01': '劳动节',
  '05-04': '青年节',
  '05-12': '护士节',
  '06-01': '儿童节',
  '06-05': '世界环境日',
  '07-01': '建党节',
  '08-01': '建军节',
  '09-10': '教师节',
  '09-27': '世界旅游日',
  '10-01': '国庆节',
  '10-02': '国庆节',
  '10-03': '国庆节',
  '10-31': '万圣夜',
  '11-11': '双十一',
  '12-24': '平安夜',
  '12-25': '圣诞节',
  '12-31': '跨年夜'
};

const DATED_HOLIDAYS = {
  '2024-02-09': '除夕',
  '2024-02-10': '春节',
  '2024-02-11': '春节',
  '2024-02-12': '春节',
  '2024-04-04': '清明节',
  '2024-06-10': '端午节',
  '2024-09-17': '中秋节',
  '2025-01-28': '除夕',
  '2025-01-29': '春节',
  '2025-01-30': '春节',
  '2025-01-31': '春节',
  '2025-04-04': '清明节',
  '2025-05-31': '端午节',
  '2025-10-06': '中秋节',
  '2026-01-01': '元旦',
  '2026-01-02': '元旦',
  '2026-01-03': '元旦',
  '2026-02-15': '春节',
  '2026-02-16': '春节',
  '2026-02-17': '春节',
  '2026-02-18': '春节',
  '2026-02-19': '春节',
  '2026-02-20': '春节',
  '2026-02-21': '春节',
  '2026-02-22': '春节',
  '2026-02-23': '春节',
  '2026-04-04': '清明节',
  '2026-04-05': '清明节',
  '2026-04-06': '清明节',
  '2026-05-01': '劳动节',
  '2026-05-02': '劳动节',
  '2026-05-03': '劳动节',
  '2026-05-04': '劳动节',
  '2026-05-05': '劳动节',
  '2026-06-19': '端午节',
  '2026-06-20': '端午节',
  '2026-06-21': '端午节',
  '2026-09-25': '中秋节',
  '2026-09-26': '中秋节',
  '2026-09-27': '中秋节',
  '2026-10-01': '国庆节',
  '2026-10-02': '国庆节',
  '2026-10-03': '国庆节',
  '2026-10-04': '国庆节',
  '2026-10-05': '国庆节',
  '2026-10-06': '国庆节',
  '2026-10-07': '国庆节'
};

const LEGAL_HOLIDAY_NAMES = new Set(['元旦', '春节', '清明节', '劳动节', '端午节', '中秋节', '国庆节']);

const SOLAR_TERMS_2026 = {
  '2026-01-05': '小寒', '2026-01-20': '大寒', '2026-02-04': '立春', '2026-02-19': '雨水',
  '2026-03-05': '惊蛰', '2026-03-20': '春分', '2026-04-05': '清明', '2026-04-20': '谷雨',
  '2026-05-05': '立夏', '2026-05-21': '小满', '2026-06-05': '芒种', '2026-06-21': '夏至',
  '2026-07-07': '小暑', '2026-07-22': '大暑', '2026-08-07': '立秋', '2026-08-23': '处暑',
  '2026-09-07': '白露', '2026-09-23': '秋分', '2026-10-08': '寒露', '2026-10-23': '霜降',
  '2026-11-07': '立冬', '2026-11-22': '小雪', '2026-12-07': '大雪', '2026-12-22': '冬至'
};

const COMMON_SOLAR_TERMS = Object.fromEntries(
  Object.entries(SOLAR_TERMS_2026).map(([date, name]) => [date.slice(5), name])
);

function parseDate(dateStr) {
  const match = String(dateStr || '').match(/^(\d{4})-(\d{2})-(\d{2})$/);
  if (!match) return null;
  return new Date(Number(match[1]), Number(match[2]) - 1, Number(match[3]));
}

function formatDateKey(date) {
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`;
}

export function getHolidayRawName(dateStr = '') {
  return DATED_HOLIDAYS[dateStr] || FIXED_FESTIVALS[String(dateStr).slice(5)] || '';
}

export function getHolidayDisplayName(dateStr = '') {
  const rawName = getHolidayRawName(dateStr);
  if (!rawName) return '';
  const baseName = rawName.replace(/假期$/, '');
  if (!LEGAL_HOLIDAY_NAMES.has(baseName)) return rawName;
  const previous = parseDate(dateStr);
  if (!previous) return baseName;
  previous.setDate(previous.getDate() - 1);
  const previousBase = getHolidayRawName(formatDateKey(previous)).replace(/假期$/, '');
  return previousBase === baseName ? `${baseName}假期` : baseName;
}

export function getCalendarHolidayBadge(dateStr = '') {
  const rawName = getHolidayRawName(dateStr);
  if (!rawName) return '';
  const baseName = rawName.replace(/假期$/, '');
  if (!LEGAL_HOLIDAY_NAMES.has(baseName)) return rawName;
  const previous = parseDate(dateStr);
  if (!previous) return baseName;
  previous.setDate(previous.getDate() - 1);
  const previousBase = getHolidayRawName(formatDateKey(previous)).replace(/假期$/, '');
  return previousBase === baseName ? '' : baseName;
}

export function getSolarTermName(dateStr = '') {
  return SOLAR_TERMS_2026[dateStr] || COMMON_SOLAR_TERMS[String(dateStr).slice(5)] || '';
}

export function getMonthCalendarTags(year, month) {
  const days = new Date(year, month + 1, 0).getDate();
  const legalDays = [];
  const festivals = [];
  const solarTerms = [];

  for (let day = 1; day <= days; day += 1) {
    const date = `${year}-${String(month + 1).padStart(2, '0')}-${String(day).padStart(2, '0')}`;
    const holiday = getHolidayRawName(date);
    const baseName = holiday.replace(/假期$/, '');
    if (holiday && LEGAL_HOLIDAY_NAMES.has(baseName)) legalDays.push({ day, name: baseName });
    else if (holiday) festivals.push({ kind: 'festival', day, name: holiday, text: `${day}日 ${holiday}` });
    const solarTerm = getSolarTermName(date);
    if (solarTerm) solarTerms.push({ kind: 'solar', day, name: solarTerm, text: `${day}日 ${solarTerm}` });
  }

  const legal = [];
  for (const item of legalDays) {
    const previous = legal.at(-1);
    if (previous && previous.name === item.name && previous.dayEnd + 1 === item.day) previous.dayEnd = item.day;
    else legal.push({ kind: 'holiday', name: item.name, dayStart: item.day, dayEnd: item.day });
  }

  return [
    ...legal.map((item) => ({
      ...item,
      text: item.dayStart === item.dayEnd ? `${item.dayStart}日 ${item.name}` : `${item.dayStart}-${item.dayEnd}日 ${item.name}`
    })),
    ...festivals,
    ...solarTerms
  ];
}

export function getUpcomingEvents(events = [], todayStr, days = 7) {
  const start = parseDate(todayStr);
  if (!start) return [];
  const end = new Date(start);
  end.setDate(end.getDate() + days);
  return events
    .filter((event) => {
      if (event.done) return false;
      const date = parseDate(event.date);
      return date && date >= start && date <= end;
    })
    .sort((a, b) => a.date.localeCompare(b.date) || Number(a.createdAt || 0) - Number(b.createdAt || 0));
}
