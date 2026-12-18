# Robust04 自律最適化計画（LLMなし）

## 1. 目的

README §6–§7 の研究目的に沿い、許可済み Robust04-derived document-to-document task で、**自律探索が固定した決定論的ベースラインより有効な Spotlight retrieval strategy を発見できるか**を評価する。単に既存の synthetic-best strategy を再実行するだけではなく、開発分割上で複数候補を自動提案・評価・選択する。

最適化目標は固定予算下の Hit@100。tie-break は MRR@100、その後に低 latency。結論は改善・改善なし・判定不能のいずれでもよく、改善を前提にしない。

## 2. 実装方針

- **LLMを実装・使用しない。** LLM proposer、DSPy/MIPRO、外部API、API key は本計画の対象外。
- 第1段階は既存の `grid` / seeded `random` / deterministic `stub` を使う。全方式で同じ search space・dev labels・試行/時間予算を使う。
- 現行 fallback search space は32候補。Robust04 campaign 用の空間・予算は別manifestで定義し、既存 fallback config / results は変更しない。
- 現行空間の全探索コストを実測する。探索空間を拡張する必要性が後で確認された場合に限り、Bayesian optimization (例: Optuna TPE) を別計画で検討する。今回の依存には追加しない。
- 既存の許可済み host corpus を読み取り専用で使用し、すべてのSpotlight queryを `mdfind -onlyin <authorized-corpus-root>` に限定する。コーパス複製、新規volume、index設定変更、reindexは行わない。
- hostのSpotlight indexは共有Data volume上であり、専用indexではない。この制約をcampaign manifest/reportに記録し、隔離index上の結果とは表現しない。
- 制限データ、document IDs、本文、qrels行、候補一覧、raw per-input resultsはrepo・issue・公開reportに保存しない。許可された入力から処理中に再生成し、永続化はaggregate counts、hash、strategy、metrics、privacy-safe ledgerに限る。

## 3. 現状と前提ゲート

2026-12-20 の読み取り専用確認:

- 既存 corpus は528,155件の `.txt`。
- corpus rootを `mdfind -onlyin` で検索した `public.plain-text` 件数も528,155件。これは属性coverageの確認であり、本文tokenの検索可否までは証明しない。
- 追加の読み取り専用確認では、`kMDItemTextContent` の4つのpositive controlsがすべて scoped queryでhitした。これは本文検索のサンプル確認であり、全 eligible inputs の本文coverageを証明しない。共有host indexであることも変わらない。
- read-only validatorで、qrels file hash一致、528,155文書、311,410 qrels rows、17,412 positive judgments、malformed rows 0を確認した。出力はaggregateのみ。
- qrelsのtopic集合は249件、repo manifestの期待値は250件。この差を解決するまでcampaignを `ready` にせず、scored runを行わない。
- `datasets/prepare_robust04.py` はread-onlyのaggregate validatorへ更新済み。inventory検証は通るが、topic count mismatchにより意図通り `blocked` のまま。
- 全 eligible inputs に対するcoverage、入力導出の一致、Robust04 scored campaign は未実施。

### G0 — Data / derivation readiness

文書数、qrels hash、qrels/topic universe、Kaseifu document-to-document seed derivationを読み取り専用で検証する。249/250差の理由を特定し、利用する入力・関連判定・topic単位のsplitを固定する。文書ID等は出力しない。不一致または根拠不足なら停止する。

### G1 — Spotlight readiness

`public.plain-text` coverageだけでなく、body-search positive controlsを `mdfind -onlyin` で確認する。scored inputsのcoverageが100%でなければ停止し、indexを操作して修復しない。

### G2 — Autonomous dev optimization

baselineをanchorとして記録後、grid / random / stubを同一search space・同一予算でdev実行する。全trialを追記型ledgerへ記録し、Hit@100最大、MRR@100 tie-break、latency tie-breakの規則で自動採択する。sealed/test dataはoptimizerに渡さない。

### G3 — Held-out evaluation and report

G0–G2を通過し、candidate・protocol・budgetを固定した後、held-out evaluationを一回のみ実施する。実行前にownerからその実行の明示的許可を得る。結果からstrategyを再調整しない。aggregate-only reportに効果量、不確実性、index/data scope、failure、制限を記録する。

## 4. 自律最適化の具体的なループ

1. frozen campaign configから許可strategy空間と予算を読む。
2. 固定baselineをdevで評価し、incumbentとして記録する。
3. proposer (`grid` / `random` / `stub`) が次の構造化strategy JSONを返す。
4. schema compilerが未知属性・範囲外値・予算超過を拒否する。
5. term extraction → query compilation → scoped Spotlight searchを実行する。
6. 固定evaluatorがqrelsに対するHit@100 / MRR@100 / latency / coverageを計算する。
7. Hit@100改善かつ制約通過なら候補を採択し、そうでなければincumbentを維持する。全試行をledgerへ記録する。
8. trial/time budget到達で停止し、最良strategyをfreezeする。
9. G3許可後のみ、一度のheld-out evaluationを別コマンドで行う。

### Strategy例

以下は現在の探索空間に含められる例で、Robust04での結果を予断しない。

```json
{
  "schema_version": 1,
  "source": ["filename", "body"],
  "extractor": "tfidf",
  "max_terms": 5,
  "fields": ["kMDItemFSName", "kMDItemTextContent"],
  "operator": "OR",
  "max_queries": 1
}
```

`tfidf` は語頻度・文書頻度に基づく決定論的特徴量であり、学習済みMLモデルではない。TPEも本計画では使わない。

## 5. 分割タスク

| ID | タスク | 依存 | 主な成果物 |
|---|---|---|---|
| R04-01 | qrels/corpus validatorと249/250 topic差の解決 | なし | 検証済みaggregate manifest、単体テスト |
| R04-02 | Kaseifu D2D derivation・seed・topic splitの監査とfreeze | R04-01 | Robust04 campaign manifest、再生成可能なsplit手順 |
| R04-03 | 既存rootのSpotlight body controls・coverage検証 | R04-01 | privacy-safe coverage/control report |
| R04-04 | 528k corpus向けoptimizerのメモリ・privacy対応 | R04-01 | bounded/streaming feature path、境界テスト |
| R04-05 | Robust04 dev上でnon-LLM自律探索を実行・比較 | R04-02〜04 | grid/random/stub ledger、aggregate report |
| R04-06 | held-out一回評価とREADME research report更新 | R04-05 + owner許可 | final report、frozen strategy decision |

GitHub issue:

- R04-01: [#3 Validate Robust04 inventory and resolve topic count](https://github.com/smapira/spotlight-lab/issues/3)
- R04-02: [#4 Freeze Robust04 document-to-document derivation and split](https://github.com/smapira/spotlight-lab/issues/4)
- R04-03: [#6 Verify scoped Spotlight body search and Robust04 coverage](https://github.com/smapira/spotlight-lab/issues/6)
- R04-04: [#5 Make optimizer data access scalable and privacy-safe for Robust04](https://github.com/smapira/spotlight-lab/issues/5)
- R04-05: [#2 Run non-LLM autonomous optimization on Robust04 dev](https://github.com/smapira/spotlight-lab/issues/2)
- R04-06: [#1 Run one-shot Robust04 held-out evaluation and report](https://github.com/smapira/spotlight-lab/issues/1)

## 6. 完了判定

計画全体の完了は、G0–G3の成果物が揃い、次の問いに証拠ベースで回答した時点とする。

> Robust04-derived task上で、許可された自律探索は固定baselineよりHit@100を改善したか。差がある場合、held-outでも維持されたか。

結論が「改善なし」または「データ/index制約により判定不能」でも、手順・ledger・aggregate reportが再現可能で、LLMを使わず、制限データが露出していなければ実験として完了とする。性能改善や下流本番採用は完了条件にしない。
