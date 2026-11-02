import assert from 'node:assert/strict';
import test from 'node:test';

import {
  getCalendarHolidayBadge,
  getHolidayDisplayName,
  getMonthCalendarTags,
  getSolarTermName,
  getUpcomingEvents
} from '../src/lib/calendarModel.js';

test('calendar mirrors target fixed festivals, 2024-2026 dated holidays, and 2026 solar terms', () => {
  assert.equal(getHolidayDisplayName('2024-02-09'), '除夕');
  assert.equal(getHolidayDisplayName('2025-10-06'), '中秋节');
  assert.equal(getHolidayDisplayName('2026-02-15'), '春节');
  assert.equal(getHolidayDisplayName('2026-02-16'), '春节假期');
  assert.equal(getCalendarHolidayBadge('2026-02-15'), '春节');
  assert.equal(getCalendarHolidayBadge('2026-02-16'), '');
  assert.equal(getSolarTermName('2026-07-07'), '小暑');
  assert.equal(getSolarTermName('2026-12-22'), '冬至');
});

test('month header separates legal holiday ranges, festivals, and solar terms', () => {
  const october = getMonthCalendarTags(2026, 9);
  assert.deepEqual(october.find((item) => item.kind === 'holiday'), {
    kind: 'holiday',
    name: '国庆节',
    dayStart: 1,
    dayEnd: 7,
    text: '1-7日 国庆节'
  });
  assert.ok(october.some((item) => item.kind === 'festival' && item.text === '31日 万圣夜'));
  assert.ok(october.some((item) => item.kind === 'solar' && item.text === '8日 寒露'));
  assert.ok(october.some((item) => item.kind === 'solar' && item.text === '23日 霜降'));
});

test('future seven-day list excludes distant and completed tasks and stays date sorted', () => {
  const events = [
    { id: 'distant', date: '2026-07-18', text: '超出七天', done: false },
    { id: 'day-seven', date: '2026-07-17', text: '第七天', done: false },
    { id: 'tomorrow', date: '2026-07-11', text: '明天', done: false, createdAt: 2 },
    { id: 'today-late', date: '2026-07-10', text: '今天稍后', done: false, createdAt: 3 },
    { id: 'today-first', date: '2026-07-10', text: '今天优先', done: false, createdAt: 1 },
    { id: 'done', date: '2026-07-12', text: '已完成', done: true },
    { id: 'invalid', date: 'n/a', text: '日期错误', done: false }
  ];

  const upcoming = getUpcomingEvents(events, '2026-07-10', 7);

  assert.deepEqual(upcoming.map((item) => item.id), ['today-first', 'today-late', 'tomorrow', 'day-seven']);
  assert.ok(upcoming.every((item) => item.done === false));
});
