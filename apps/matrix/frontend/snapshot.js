// Synthetic placeholder acceptance record. NOT real evaluation data and NOT live data.
const acceptance = {
  label: "示例验收记录（合成数据）",
  date: "2026-01-01",
  valid: 12,
  absent: 3,
  lenientOutcome: 25.0,
  strictOutcome: 5.0,
  lenientCitation: 25.0,
  strictCitation: 5.0,
  lenientConclusion: 50.0,
  strictConclusion: 25.0,
  multiAll: 10.0,
  multiAny: 30.0,
  multiTotal: 4,
  first: { completed: 8, failed: 2, insufficient: 1, interrupted: 1 },
  retry: 2,
  fabrication: 50,
  note: "合成占位数据，仅用于界面演示；不是真实评测记录。"
};
window.MATRIX_ACCEPTANCE = acceptance;
