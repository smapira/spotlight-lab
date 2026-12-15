# 評価設計 (Evaluation)

> Phase 0 成果物。`documents/plan.md` §6 および `README.md` §7 に対する設計回答。
> 検証日: 2026-12-15。各決定に採用理由・代替案・トレードオフを記録する (§9 要件)。

## 0. 評価の主対象と不変条件

- 主対象は候補取得性能 (candidate retrieval coverage) であり、下流 ranker の並べ替え性能ではない。
- 主指標・採否則は campaign 開始前に固定し、開発中の変更を禁止する。変更は新規 campaign 分岐とする。
- 評価器・正解データは AI の書換範囲外。sealed test は採否確定後の最終評価コマンドでのみ実行する。

## 1. 指標定義

### 1.1 取得指標 (plan.md §6 の 8 指標)

| 指標 | 定義 (本研究の正) | 計算の委譲 |
|---|---|---|
| Hit@1 / Hit@10 / Hit@100 | 対象入力のうち、先頭 K 件の unique 候補に既知適合が 1 件以上含まれる割合 | `ir_measures` (または PyTerrier 実験経由) |
| Recall@K | 既知適合集合のうち先頭 K 件に含まれる割合の平均 | 同上。Hit@K と混同しない |
| MRR | 最初に現れる既知適合の逆順位の平均 (K 以降は 0 扱い。MRR@K として報告) | 同上 |
| nDCG |  graded 適合 (Robust の 0/1/2) を考慮する順位指標。`rel` 閾値を明示する | 同上。`rel` 条件つきで報告 |
| Latency | クエリ発行から候補確定までの wall-clock (p50/p95 + 試行平均)。adapter・interface 別に記録 | adapter 計測 |
| API Cost | LLM 呼び出しの token・金額見積。model/version・prompt hash と紐付け | proposer/provider 計測 |

- K は campaign 固定 (既定 K=100)。複数クエリ時は所定の重複排除・fusion 則と総候補予算を適用した上で同一 K を用いる。
- Hit@K と Recall@K の区別 (README §7) を報告雛形に明記する: 前者は「1 件でも拾えたか」、後者は「既知適合の何割を拾えたか」。下流 ranker が候補集合を並べ替えるだけなら Hit@1 ≤ 候補 Hit@K の上限を越えられない。
- 空結果率 (empty-result rate)・index coverage も副指標として必須報告する (失敗帰属のため)。

### 1.2 主指標・tie-break・制約 (目的関数)

- 決定 E1: 主指標は開発 Hit@100、副順位は MRR@100、次点は latency 低、とする (README §7 の継承)。
  - 採用理由: 候補取得の改善を主対象に据え、順位の微差と速度を段階的に評価できる。Kaseifu のような下流再順位付けを見据えると K=100 の coverage が律速になる。
  - 代替案: (a) nDCG@10 主、(b) Hit@1 主、(c) 複合スコア。(a)(b) は候補取得の改善を見落とす。(c) は重みが恣意的で監査不能。
  - トレードオフ: Hit@100 は飽和しやすく差が出にくい。tie-break と信頼区間で補い、飽和時は K を下げる別 campaign で感度分析する。
- 制約 (予算): 候補予算・クエリ数・timeout・API 費上限のいずれか超過は失格 (採否に関わらず記録は残す)。制約値は campaign manifest に凍結する。
- 決定 E2: 主指標・tie-break・制約を campaign 開始前に凍結する。
  - 採用理由: 指標漁り (metric hacking)・開発 test への過適合を防ぐ。
  - 代替案: 途中での指標変更を許す。却下理由: 採否の監査可能性が崩れる。
  - トレードオフ: 途中で不適切と気づいても当該 campaign では直せない。新規 campaign で修正し、旧結果は破棄せず残す。

## 2. ベースラインと比較計画

必須ベースライン (plan.md §6):

| ベースライン | 役割 | 実装の既定 |
|---|---|---|
| Spotlight baseline | 素朴戦略 (例: filename tokens, OR, 小語数) の開発・sealed 両測定。常時残す | strategy A 相当。campaign ごとに固定 |
| BM25 | 外部参照検索器。情報・索引条件差を明示した上での参考値 | PyTerrier/Terrier または軽量実装。同一 topics/qrels・同一指標 |
| TF-IDF | 決定論的語選択の参照。Phase 1 の最強決定論的経路の土台 | `features.py` の tfidf + 同一 budget |
| random search | 同一空間・同一予算での非系統探索の対照 | optimizer 同梱 |
| grid search | 同一空間・同一予算での系統探索の対照 | optimizer 同梱 |

- 追加の対照 (Phase 2): PRF-inspired 拡張 vs query2doc-inspired 拡張。exact RM3 等価を主張せず、accessible documents 由来の語抽出として比較する。
- 決定 E3: 最適化の第 1 対照を random/grid にし、LLM の価値を予算統制下で測る。
  - 採用理由: RQ3 に答えるには同一条件の対照が不可欠。LLM の見かけの改善が探索量の差でないことを示す。
  - 代替案: LLM のみで改善率を報告。却下理由: 費用対効果・再現性の評価にならない。
  - トレードオフ: grid が高次元で爆発する。空間は Phase 1A の知見で絞り、random を既定対照にする。
- 注意 (README §7 の継承): BM25/TF-IDF は Spotlight と情報可用性・索引・計算が異なる外部参照であり、「Spotlight が BM25 に一致すべき」という前提を置かない。差の解釈は条件差の表と共に報告する。
- Kaseifu pilot の歴史値 (BM25 44% 等) は統制比較ではないためベースラインに据えない。再測定値を用いる (related-work §9 に記録)。

## 3. dev/test 分離と漏洩防止

- 分割は topic 単位・事前凍結 (experiment-protocol P5)。開発で使った topic・labels を sealed に持ち込まない。sealed は最終評価のみ・繰返し調整禁止。
- 開発ラベルは per-document 生成器に見せない。ledger 要約は集計・bounded 診断に留め、文書対応表化を禁止する。
- 決定 E4: sealed test への繰返し適用 (test-set tuning) を禁止し、違反検出のために sealed 実行回数を ledger に記録する。
  - 採用理由: 過適合の主要経路を塞ぐ。
  - 代替案: sealed の繰返し利用を許す。却下理由: 報告値の信頼性が崩れる。
  - トレードオフ: sealed の試行錯誤ができない。開発分割内での cross-validation・fold 評価で事前に分散を見る。

## 4. 未判定・欠測の扱い

- 決定 E5: 既定方針は「unjudged を一律不適合とみなさず、判断カバレッジ (Judged@K) を別途報告する」。
  - 採用理由: Robust 由来の深い判定でも未判定は残り、一律不適合扱いは Spotlight の新規発見を penalize する。カバレッジ併記で結論の割引を可能にする。
  - 代替案: 一律不適合扱い。却下理由: 簡便だが新規適合の発見を評価できない。
  - トレードオフ: 指標の解釈が複雑になる。報告雛形に Judged@K を必須列にして吸収する。
- 入力文書の自己除外、corpus snapshot 不一致、coverage 不足の trial は scored 集計から除外し、除外率・理由を報告する。除外の多い campaign の結論は割り引く。

## 5. 統計・不確かさの報告

- 開発選抜は点推定 + 制約で行い、sealed 報告では信頼区間または paired 差の不確かさを付す (例: topic 単位の paired bootstrap/CI、または `scipy`/`statsmodels` による検定。PyTerrier 実験の出力と併記)。
- 繰返し不安定な条件は反復測定し、反復回数・seed・分散を ledger に残す。
- 決定 E6: 有意差の機械的閾値だけで採否を決めず、効果量・コスト・カバレッジを併記する。
  - 採用理由: 小 sample・多比較の下での p 値信仰を避ける。
  - 代替案: p<0.05 のみで採否。却下理由: 実用差 (latency・cost) を無視する。
  - トレードオフ: 報告が重くなる。campaign report 雛形の固定列で吸収する。

## 6. 合格・凍結の条件 (acceptance)

- 開発採否 (per trial): 決定論 evaluator が「開発 Hit@100 改善 ∧ 制約 pass ∧ 重複でない」を満たす場合のみ keep。tie は MRR@100→latency の順で判定する。
- campaign freeze: 予算到達または trial 上限で freeze し、best を seal する。sealed 評価は別コマンド (`evaluate --split test`) で 1 回を原則とする。
- 報告合格: 主指標・副指標・ベースライン対照・カバレッジ・latency/cost・再現性メタデータが campaign report に揃っていること。失敗事例・限界の記載を必須とする (Phase 5 への接続)。

## 7. 未検証・リスク

1. `ir_measures` の measure 名・`rel` 閾値の最終選定は Phase 2 の doctor で確定する (Robust の graded 0/1/2 扱いを含む)。
2. 日本語 fixture の指標は英語 Robust と同一式で計算するが、母集団が異なるため混ぜた平均で結論しない。
3. mdfind の timeout・打切り時の順序保証は Phase 1A で測定する。それまで latency 計測は暫定 (adapter 計測 + campaign 記録)。

## 8. T2 確定 (2026-12-16, G2 レビュー待ち)

- 決定 E7: 指標エンジンは `ir_measures` 委譲 (`Success@k`=`Hit@k`、`R@k`=`Recall@K`、`RR@k`=`MRR@K`、`nDCG@k`、`Judged@k`。`ir-measures` 0.4.3 で検証) とし、`rel` 閾値は委譲前に qrels 二値化で吸収する (manifest に `rel_threshold: 1` を記録)。不在時は定義一致の stdlib fallback (200 件のランダム差分テストで検証)。採用理由: 版差による `rel` パラメータ差異を manifest 側で吸収し、再現性をエンジン版に依存させない。nDCG の gain は linear (binary のため exp と一致)。
- 決定 E8: E5 の「unjudged を一律不適合とみなさず」は `report-only` として運用する: 指標計算は標準通り (unjudged の gain は 0) だが、unjudged 文書に不適合ラベルを付けず、Judged@K (< 0.5 で結論割引の警告) を必須列にする。代替案 (判断済みのみで正規化) は標準定義を崩すため不採用。
- 決定 E9: BM25/TF-IDF 参照系は stdlib 実装 (`reference.py`。式は module docstring に固定)。Java 不可のため PyTerrier 経路は不可、scikit-learn 追加は 56 文書規模に見合わないため見送り。条件差 (全文 vs Spotlight 索引) の注意書きを report に必須化した。

---

*関連文書: experiment-protocol (運用・凍結・分離)、architecture (evaluator/ledger 境界)、implementation-plan (指標確定・report 雛形のタスク)。*
