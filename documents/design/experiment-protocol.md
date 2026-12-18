# 実験プロトコル (Experiment Protocol)

> Phase 0 成果物。`documents/plan.md` §3–§6 および `README.md` §5–§7 に対する運用設計。
> 検証日: 2026-12-15。各決定に採用理由・代替案・トレードオフを記録する (§9 要件)。

## 0. 適用範囲と用語

- 本書は Phase 1 以降の全実験運用 (probe・benchmark・optimization・sealed test) の共通規則である。個別 campaign の数値 (試行数・予算・分割) は `configs/` の凍結 manifest で定め、本書の規則に従って記録する。
- 用語: campaign = 固定条件で行う一連の試行。trial = 1 戦略の 1 評価。development (dev) = 仮説生成・採否に使ってよい分割。sealed test = 採否確定後の最終評価のみに使う分割。

## 1. 研究課題と実験の対応 (RQ → 観測)

| RQ (README §2) | 問い | 実験での回答形式 |
|---|---|---|
| RQ1 | どの属性・演算子が候補取得・順序・latency に効くか | Phase 1A probe の要因別 coverage・candidate count・latency 表。内部実装の断定はしない |
| RQ2 | どの入力特徴・クエリ生成が固定予算下の coverage を最大化するか | 開発 Hit@100 (固定 K=100) を主指標とする戦略比較。予算超過は失格 |
| RQ3 | 自律探索は固定・非 LLM 最適化を上回るか | 同一空間・同一予算での random/grid vs LLM proposer の対照。開発で選抜→sealed で検証 |
| RQ4 | 言語・形式・配置・OS 版を超えて汎化するか | 英語 Robust 由来 + 日本語・混在形式 fixture の別軸評価。OS build 別の再現記録 |

- 決定 P1: RQ ごとに主成果物を分け、RQ1=probe 表、RQ2/RQ3=ledger+採否戦略、RQ4=汎化 fixture 報告とする。
  - 採用理由: 単一指標に畳むと失敗要因の帰属ができない (例: 索引未完と戦略不良の混同)。
  - 代替案: 全 RQ を Hit@100 一本で評価。却下理由: RQ1 の観測実験が最適化指標に飲まれる。
  - トレードオフ: 報告が増える。`results/` の campaign report 雛形で吸収する。

## 2. 独立変数 (plan.md §5) と構造化戦略

独立変数として以下を構造化 strategy JSON の field に写像し、実験ごとにコードを書き換えない:

| §5 の変数 | strategy/config の写像 | 備考 |
|---|---|---|
| 入力情報 (filename/body/metadata/dir) | `source` | 複数選択可。A→A′ 例のように段階拡張 |
| 特徴抽出 (頻出語/TF-IDF/固有表現/AI 意味特徴) | `extractor` + `max_terms` | AI 抽出は Phase 2 以降の任意 |
| クエリ生成 (Rewriting/Expansion) | `rewriter` (Phase 2 以降) + compiler 則 | Phase 1 は `tokens/tfidf` のみ |
| Spotlight 検索属性 | `fields` (allow-list) | Phase 1A で可用性を確認してから拡張 |
| AND/OR 等 | `operator` (+将来 grouped 式) | 初版は OR/AND のみ |
| 検索語数 | `max_terms` | 上限は予算と連動 |
| 検索範囲 | campaign config の `corpus_root` + adapter `-onlyin` | 戦略ではなく固定条件 |
| 候補取得件数 | campaign config の `candidate_budget` (既定 K=100) | 主指標の K と一致させる |
| 複数クエリ統合 | `max_queries` + 固定 fusion 則 | 順序・重複排除則は campaign で凍結 |

- 決定 P2: 可変 (strategy) と固定 (campaign) を分離し、固定側の変更は新規 campaign 分岐とする。
  - 採用理由: 条件を変えたまま採否を続けると開発指標への過適合・漏洩の温床になる。
  - 代替案: 全条件を strategy に載せる。却下理由: 探索空間が爆発し、予算・再現性の統制が効かない。
  - トレードオフ: campaign 分岐が増える。manifest の hash 管理で追跡する。

## 3. Phase 1A — ブラックボックス Probe 運用

### 3.1 隔離コーパスと read-only 運用

- 専用 volume (例 `/Volumes/SpotlightLab/`) に合成ファイルを置き、`mdfind -onlyin` で範囲限定する。research volume 外の探索・書込み・自動 reindex を禁止する。
- `mdls` で属性可用性を確認し、`mdfind` で文書集合を取得する。interface (CLI/API) を trial ごとに記録する。
- 決定 P3: 実験対象を隔離データセットに限定し、adapter に root 強制・reindex 禁止を実装する。
  - 採用理由: plan.md §7 の要請。Spotlight の OS 所有索引への副作用・private 情報の混入を防ぐ。
  - 代替案: 既存ホーム直下で実験。却下理由: 再現不能・privacy 事故・索引汚染の恐れ。
  - トレードオフ: volume 準備・ingestion 待ちの運用が増える。index coverage 確認を scored 実験の前提条件にして吸収する。

### 3.2 Probe マトリクス (README §5 を運用化)

| Probe | 操作 (独立) | 観測 (従属) | 合格条件の例 |
|---|---|---|---|
| 属性可用性 | filename/title/keywords/text/content-type の有無 | `mdls` による値の有無と、値を確認した属性の `mdfind` 検索結果を別々に記録 | 値が確認できない fixture は属性検索の「不可」ではなく未判定 |
| 一致意味 | 完全一致/wildcard/case・diacritic 修飾 | 返却集合 | `*paris*` vs `paris` の差分表 |
| boolean | AND/OR/括弧 | coverage・件数 | 過度な絞り込み・爆発の検出 |
| テキスト挙動 | 語頻度・文書長・希少語 | 集合+観測順序 | 頻度効果の有無の記録 (断定なし) |
| 文脈 | 配置・timestamp・形式・言語 | 一致・順序の変化 | 言語・形式別の差分表 |
| 索引安定性 | ingestion 待ち・繰返し・(禁止: reindex) | coverage・再現性・latency | coverage 100% 未満では scored 実験に入らない |

- 合成 fixture で期待メンバーを Spotlight と独立に記録し (ground truth の外部保持)、取得前に coverage を確認する。coverage 不足の trial は scored 対象外 (失敗理由を ledger に記録)。
- 属性検索可否を評価するときは、(1) `mdls` で fixture の対象属性値が確認できたか、(2) その既知値を指定した `mdfind -onlyin` が当該 fixture を返したか、(3) 同一 root で filename/full-text の陽性対照が機能したかを分離記録する。値未確認、または対照が動かない場合は未判定とし、0 件を検索不可の証拠にしない。
- 順序は観測事実としてのみ扱い、Finder UI 順序との同一視・スコア API の想定を禁止する。
- 決定 P4: 単一要因 → 小規模交互作用 (factorial) の順に進め、要因を混ぜた最適化に直行しない。
  - 採用理由: README §6 の A→A′ の教訓 (単離→組合せ)。交互作用の halo を避ける。
  - 代替案: 最初から組合せ探索。却下理由: 失敗帰属ができない。
  - トレードオフ: 実験数が増える。合成 fixture の小ささ・自動化で吸収する。

## 4. ベンチマーク運用 (dev/test 分離・凍結)

### 4.1 Robust04 由来ベンチマークの扱い

- 英語土台として TREC Robust04 由来の document-to-document 関連を用いる。Kaseifu benchmark と comparable な導出を再利用または文書化し直し、topic 単位で leakage しないよう分割する (README §7)。
- ライセンス遵守: 制限コーパス実体は repo に置かず、準備スクリプト + manifest (+hash) のみ保存する。`ir_datasets` (`trec-robust04` / 後継 `disks45/nocr`) の取得手順・agreement 要件を manifest に明記する。
- 開発/test は topic ID で分割する (例: Huston & Croft 2014 の 5-fold を参考に dev/test を固定)。一度 sealed に回した topic を開発に戻さない。
- 決定 P5: 分割はトピック単位・事前凍結とし、文書単位のランダム分割を禁止する。
  - 採用理由: 同一 topic の文書が両分割に跨ると query 生成の手がかりが漏洩する。
  - 代替案: 文書ランダム分割。却下理由: 漏洩検出が困難。
  - トレードオフ: topic 数が減り分散が増える。信頼区間・paired 評価 (evaluation 参照) で不確かさを明示する。

### 4.2 固定条件 (campaign freeze)

campaign 開始前に以下を凍結し、manifest hash として ledger に刻む: 候補予算・クエリ予算・timeout・コーパス snapshot・関連判定版・seed・adapter・順序/fusion 則。主指標と採否則も凍結する (evaluation 参照)。

### 4.3 除外・未判定の扱い

- 入力文書自体を結果集合から除外する (自己取得の除外)。
- missing/unjudged ラベルは宣言方針に従う: 既定は「unjudged を不適合とみなさず、判断カバレッジ (judgment coverage) を別途報告する」。カバレッジが低い campaign の結論は割り引く。詳細は evaluation。
- 多言語・混在形式 fixture は英語 Robust とは別の軸で報告し、混ぜた平均だけで結論しない (RQ4)。

## 5. 自律ループ運用 (plan.md §4)

手順 (README §6 の A→A′ 運用 + 擬似コードを正とする):

1. 現戦略・過去 ledger を取得する。
2. AI が成功・失敗要因を分析する (開発診断のみ入力)。
3. AI が 1 つの構造化 mutation + 明示仮説を提案する。
4. schema 検証→重複検査→同一予算で実行する。
5. 決定論 evaluator が指標・制約から採否を判定する。
6. 条件・結果・判定理由を永続化する (成功も失敗も残す)。
7. 次の仮説生成に利用する。定期的に対照 (非 incumbent) 探索を混ぜる。
8. 試行・時間・API 費のいずれかが上限に達したら freeze する。

- エージェント境界: AI は evaluator・sealed labels・search budget・test split・corpus を変更できない。変更提案は人間向け issue として出す (実装は人間承認後の新規 campaign)。
- 開発ラベルは per-document 生成器に見せない。失敗分析が文書対応表 (lookup table) 化しないよう、ledger 要約は集計・bounded 診断に留める。
- 決定 P6: 予算 (試行/時間/API 費) を config 必須項目にし、optimizer が毎試行強制する。
  - 採用理由: LLM loop の暴走・課金事故を防ぐ。autoresearch の固定予算の教訓。
  - 代替案: 試行数のみ上限。却下理由: 時間・API 費の尾が残る。
  - トレードオフ: 上限が tight だと探索不足になる。campaign report に予算消化率を必須記載し、次 campaign の根拠にする。

## 6. 再現性メタデータ (trial 必須項目)

README §9 の列挙を運用必須とする: strategy hash・親・仮説・dataset 版+split hash・OS build・index coverage・adapter・生成クエリ・出力参照 (privacy-safe)・指標・latency・model/version・prompt hash・token/cost・判定・失敗理由。

加えて macOS 版・`mdls`/`mdfind` の interface・corpus snapshot hash・seed・fusion 則・PyTerrier/Java 有無 (使用時) を記録する。private 内容・フルパス・認証情報は ledger に載せない。

## 7. 未検証・ゲート条件

1. 現行 macOS での属性可用性・ingestion latency・繰返し安定性は Phase 1A で測定する。それまで timeout・coverage 閾値は暫定。
2. Kaseifu 導出の文書が未入手なら Phase 2 開始ゲート (入手 or 再導出の文書化) とする。
3. Robust 実体の入手時期が遅れる場合、合成 + 公開小規模集合で先行し、Robust 置換を別 campaign とする (混ぜない)。

## 8. T2 確定 (2026-12-16, G2 レビュー待ち)

- フォールバック campaign `benchmark-fallback-2026-12-16` で P5–P6 を具体化した: topic 単位・事前凍結 (dev 8 / test 4)、凍結値 (K=100・`rel_threshold` 1・fusion `concat-dedup-first`・予算 max_queries 1 / timeout 30s / cost 0・coverage 必須 1.0)、sealed は固定ベースラインの記録として 1 回のみ実行し、再実行は `sealed_runs.jsonl` のガードが拒否する (理由付きの明示再実行のみ可)。
- Robust 実体は `pending-entity` (NIST agreement が必要で不在) のため、`disks45/nocr` 後継の選択・取得手順を `datasets/robust04_manifest.json` に記録し、置換を別 campaign とした (上記 3 の実施)。

---

*関連文書: architecture (module 境界)、evaluation (指標・ベースライン・採否則)、implementation-plan (Phase 1 以降のタスク)。*
