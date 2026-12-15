# Validated strategy — Kaseifu 受渡し・互換メモ (T5-02)

> 凍結日: 2026-12-16。対象 campaign: `benchmark-fallback-v1` (フォールバック合成 corpus)。
> 本書は `strategies/validated-fallback-2026-12-16.json` (+ `.meta.json`) の人間向け受渡し文書である。
> 測定値は観測事実として記録する。順序は観測順序としてのみ記録し、内部の仕組みに関する断定はしない (表現規約 lint 済み)。

## 1. 凍結戦略

- ファイル: `strategies/validated-fallback-2026-12-16.json` (sidecar: `.meta.json`)
- strategy hash: `2c5a9f7b6b53f307` (算出法は §5)
- schema 版: `1` (`configs/strategy-schema-v1.json` + T4 addendum。`rewriter: none` は恒等写像)
- 戦略本体:

```json
{
  "schema_version": 1,
  "source": ["filename"],
  "extractor": "tokens",
  "max_terms": 3,
  "fields": ["kMDItemFSName", "kMDItemTextContent"],
  "operator": "AND",
  "max_queries": 1,
  "match": "substring",
  "modifiers": "cd",
  "rewriter": "none",
  "rewriter_params": {}
}
```

- golden 生成例 (compiler 出力。等価性契約の固定例):

```text
((kMDItemFSName == "*harbor*"cd || kMDItemTextContent == "*harbor*"cd) &&
 (kMDItemFSName == "*invoice*"cd || kMDItemTextContent == "*invoice*"cd) &&
 (kMDItemFSName == "*settlement*"cd || kMDItemTextContent == "*settlement*"cd))
```

- 選定根拠 (要約。全文は `documents/research-report.md`): T3 grid best の決定論戦略を凍結した。
  dev 観測値は Hit@100 1.0 / MRR@100 0.9 (実 adapter 測定、`ir_measures` 0.4.3)。
  T3 random best は同値だが `max_terms` 5 が 3 と同動作 (filename 語が 2 語) のため単純な 3 を採った。
  T4 stub `q2d-distill` の MRR@100 1.0 は stub 擬似文書 (source 語彙 echo) の人工物であり、
  実 LLM の証拠ではないため validated として採用しない。実 LLM 効果は未測定 (API キーなし・remote client 未実装)。

## 2. Kaseifu 側の利用条件

- 予算: `max_queries_per_topic: 1`、`query_timeout_s: 30`、`max_cost_per_topic: 0.0`、候補 K=100 (campaign 凍結値。超過は失格扱い)。
- adapter: `mdfind -onlyin <corpus_root>` の read-only 検索。research volume 外の探索・書込み・自動 reindex (誘発操作を含む) を禁止する。
- 除外則: 入力文書自体を結果集合から除外する (自己取得の除外)。
- fusion: `concat-dedup-first` (複数クエリ時は所定の重複排除・統合則と総候補予算を適用。本戦略は `max_queries: 1`)。
- 未判定の扱い: `report-only` (unjudged を一律不適合とみなさず、Judged@K を併記する。Judged@K が低い campaign の結論は割り引く)。
- schema 版・hash: 利用側は `schema_version == 1` を確認し、canonical hash が `2c5a9f7b6b53f307` と一致することを検証する (`_` 始まりキーはコメントであり hash に入らない)。
- campaign manifest 参照: `experiments/benchmark-fallback-2026-12-16.json` (dev/test 分割・qrels hash・snapshot・指標定義) および最終評価 `experiments/final-2026-12-16.json` / `results/final-2026-12-16/`。
- 本戦略の測定条件: フォールバック合成 corpus (56 文書・12 topics) 上の観測値であり、Robust04 実体での測定ではない。Judged@K・coverage・除外率・latency/cost は最終評価 (`results/final-2026-12-16/`) と研究報告 (`documents/research-report.md`) を参照する。

## 3. 本研究の範囲外 (明記)

- destination recommendation (取得候補からの行動先推薦) の評価は本研究の範囲外である。
- 人間の cognitive load (認知負荷) の評価は本研究の範囲外である。
- 検索候補の取得性能 (candidate Hit@K 等) のみが本研究の測定対象であり、下流 ranker の並べ替え性能・行動精度の主張は含まない。

## 4. Rust 互換の注意

- JSON interface のみで受渡しする。下流は Python runtime なしで利用できる。
- キー順: hash 用 canonical 形は `json.dumps(sort_keys=True, ensure_ascii=False)` の UTF-8 とする。ファイル上のキー順序に依存しない。
- 数値: `schema_version` / `max_terms` / `max_queries` は JSON 整数 (真偽値・文字列・小数と混同しない)。
- 正規化: Unicode は原文のまま (NFC 等の暗黙変換をしない)。比較・hash は UTF-8 byte 列で行う。
- compiler golden の等価性契約: 述語形 `<attr> == "<pattern>"<modifiers>`、escaping (`\\` → `\\\\`、`"` → `\\"`)、部分一致の `*...*` 付加、複数 fields の `||` 結合、複数語の `&&` 結合と括弧付け、既定 `match: substring` / `modifiers: cd` を再実装が満たすこと。検証は `tests/test_validated_export.py` の golden 例で行う。
- `rewriter: none` (+ 空 params) は恒等写像であり、hash 入力から除外される (明示の有無で hash は変わらない)。非既定 rewriter は hash に含まれる。
- `_` 始まりキー (`_export` 等) はコメントであり、検証・hash・クエリ生成に影響しない。strategy 本体と export メタデータはこの規則で分離する。
