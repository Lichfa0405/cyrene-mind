// Static acceptance record (R2.5-03A). This is NOT live production data.
const acceptance = {
  label: "R2.5-03A 验收记录（静态）",
  date: "2026-12-28",
  valid: 54,
  absent: 5,
  lenientOutcome: 42.6,
  strictOutcome: 5.6,
  lenientCitation: 42.6,
  strictCitation: 5.6,
  lenientConclusion: 64.8,
  strictConclusion: 46.3,
  multiAll: 8.3,
  multiAny: 33.3,
  multiTotal: 12,
  first: { completed: 48, failed: 9, insufficient: 1, interrupted: 1 },
  retry: 10,
  fabrication: 100,
  note: "静态验收记录，不是实时数据；完整原始评分不在本页展示。"
};
window.MATRIX_ACCEPTANCE = acceptance;
