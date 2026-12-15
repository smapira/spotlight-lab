# README `docs/` 記載との差分メモ (T0-01)

> T0-01 受け入れ条件「README の `docs/` 記載との差分メモ」。正本の決定は `documents/design/architecture.md` D8。本メモは差分の所在記録であり、決定の重複定義ではない。

## 差分

- `README.md` §8 のリポジトリ構成図は成果物置き場を `docs/` と記載している。
- Phase 0 の契約 (`documents/plan.md` §9 の成果物パス) および実態は `documents/` であり、`documents/` を正とする (architecture D8)。
- 読み替え: README の `docs/` → `documents/`。

## 対応

- 本計画 (`documents/plans/implementation-plan.md` T5-03) で README 側を追従修正する。T5-03 は実装確定後 (T3–T5 確定後) のタスクであり、T0 では本メモの記録に留める。
- 上記以外の README §8 記載 (layout・CLI 例) は計画 interface として維持し、実装との整合性確認も T5-03 で行う。

## 解消 (T5-03、2026-12-16)

- README §8 を実装の実態に更新し、`docs/` 記載は `documents/` に統一した。CLI 例は実際の `--help` と一致させ (`doctor` / `probe` / `benchmark` / `optimize`。`evaluate` コマンドは存在しないため sealed 経路は `benchmark run --split test` と記載)、ステータス行を実施済み範囲と残課題の記述に置き換えた。最終報告 (`documents/research-report.md`) と setup (`documents/setup.md`) へのリンクを追加した。
