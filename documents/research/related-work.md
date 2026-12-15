# 関連研究調査 (Related Work)

> Phase 0 成果物。`documents/plan.md` §2 に対する調査回答。
> 言語方針: 本文は日本語、技術識別子・引用・論文タイトルは原語のまま。
> 検証日: 2026-12-15 (Web による一次情報確認)。断りのない事実は同日確認。
> 事実 (検証済み) と設計提案 (未検証・これから検証) を分けて記述する。

## 0. 要旨と採用判断の一覧

| 先行研究 | 本研究での採用 | 再利用するもの | 再利用しないもの |
|---|---|---|---|
| Karpathy autoresearch (工程手法) | 採用 (ワークフロー・パターンのみ。コードの fork なし) | 固定評価・keep/discard・ledger・単純性基準・予算固定の比較可能性 | `train.py` の nanochat 学習コード、GPU 学習基盤 |
| Rewrite–Retrieve–Read / Query Rewriting (Ma et al., EMNLP 2023) | 採用 (アーキテクチャ原則のみ。RL 学習は初期不採用) | 検索器固定・クエリ適応分離の原則、プロンプト書き換えの出発点 | 小規模 rewriter の RL 学習 (Phase 1 では実施しない) |
| Query2doc (Wang et al., EMNLP 2023) | 条件付き採用 (Phase 2 で適応法として評価) | few-shot 擬似文書生成→語彙抽出の着想、BM25 改善のエビデンス | 擬似文書の素朴な連結 (Spotlight の語彙クエリに適合しないため蒸留が必要) |
| DSPy / MIPRO (Opsahl-Ong et al., 2024) | 条件付き採用 (Phase 3 以降、LLM 書き換えが有効な場合のみ) | 外部検索指標で指示・例示を最適化する枠組み (MIPROv2) | Phase 1–2 での全面導入 (評価コストが高く費用対効果が未確認) |
| PyTerrier (+ ir_datasets / ir_measures) | 採用 (評価・外部ベースライン用。Spotlight 本体の実装には使わない) | `pt.Experiment` の比較実験パターン、BM25/TF-IDF 参照系、指標計算の委譲 | Spotlight を PyTerrier Retriever として包むこと (v1 では file-based 連携に留める) |

採用基準は `documents/plan.md` §9 の通り: 研究妥当性・再現性・実行コストを優先し、不要な独自実装を避ける。

## 1. Autoresearch — karpathy/autoresearch

- 公開コード: https://github.com/karpathy/autoresearch (確認日 2026-12-15)
- 論文ではなく公開コード+運用ドキュメントが本体。README の自己説明によれば「single-GPU nanochat training を一晩かけて自律実験する」ための最小構成。
- 参照したファイル:
  - `README.md` — 目的・固定 5 分予算・`val_bpb` (低いほど良い、語彙サイズ不変で比較可能) の定義、単一 GPU (H100 で試験) 要件。
  - `program.md` (114 行、確認日 2026-12-15) — エージェント指示: `prepare.py` 改変禁止・依存追加禁止・評価 harness 改変禁止、初回は baseline 計測、`results.tsv` (commit / val_bpb / memory_gb / status / description) に全試行を記録、改善すれば keep・悪化すれば revert、タイムアウト 10 分で discard、人間の確認を待たずに継続。
  - `pyproject.toml` — `requires-python = ">=3.10"`、依存は `torch==2.9.1` (CUDA 12.8 index)、`numpy`、`pandas`、`pyarrow`、`requests`、`rustbpe`、`tiktoken`、`kernels`、`matplotlib`。
- ライセンス: MIT (GitHub リポジトリ表示。確認日 2026-12-15)。
- 依存・導入コスト:
  - ライセンス費用なし。`uv sync` + `uv run prepare.py` で tokenizer/データ準備 (数分と README に記載)。
  - 実行コストは GPU 時間とエージェント LLM の API 費用。本研究の 1 試行は Spotlight 検索 (ミリ秒〜秒オーダー) であり、5 分学習とは桁が異なるため、試行予算の考え方だけを借りる。
  - プラットフォーム制約: 本家は NVIDIA 単一 GPU 前提。macOS fork がコミュニティに存在する (README の Notable forks に記載) が、本研究は学習を行わないため fork は不要。
- 再利用可能な研究手法・モジュール:
  - 自律ループの骨格: 提案 → 固定評価 → keep/discard → ledger 記録 → 次の仮説。`spotlight-lab` の §4 ループ (取得→分析→仮説→実行→評価→採否→永続化) に直接写像できる。
  - 不変評価の分離: `prepare.py` を人間専用・`train.py` をエージェント可変に対応させる分離は、本研究の「evaluator・正解データは AI の書換禁止」境界 (plan.md §7) の先例になる。
  - 単純性基準 (simplicity criterion): 微小改善と複雑性のトレードオフを明示する採否判断の材料。
  - 固定予算による比較可能性: 時間固定が異なる変更を同条件で比べる仕組み。本研究では試行数・時間・API 費の上限 (plan.md §4) に対応。
- 採用判断: **ワークフロー・パターンを採用し、コードは fork しない**。
  - 採用理由: 決定論的評価とエージェント提案の分離という本研究の中核制約と一致し、追加依存ゼロで導入できる。
  - 代替案: (a) 全文 Codex/Claude に投げる非構造ループ、(b) LangChain 等のエージェント枠組み導入。いずれも評価不変性・再現 ledger の保証が弱いか依存が重いため不採用。
  - トレードオフ: nanochat 用の詳細 (BPE、MFU、VRAM 監視) は本研究に不要であり、持ち込むと保守負債になる。`results.tsv` の 5 列は `trial ledger` の最小出発点としては有用だが、ハッシュ・親試行・データセット版・OS 版・コスト等の研究メタデータ (README §9 要求) には拡張が必要。詳細は `documents/design/architecture.md`。
- 検証メモ: star/fork 数などの人気指標は変動するため本書では採用根拠にしない。program.md の行数・pyproject の依存版は確認時点の `master` のものであり、将来変わり得る。

## 2. Query Rewriting — Rewrite–Retrieve–Read (Ma et al., EMNLP 2023)

- 論文: Ma, X. et al. (2023). *Query Rewriting in Retrieval-Augmented Large Language Models*. EMNLP, pp. 5303–5315.
  - ACL: https://aclanthology.org/2023.emnlp-main.322/ (DOI: 10.18653/v1/2023.emnlp-main.322、確認日 2026-12-15)
  - arXiv 版: https://arxiv.org/abs/2305.14283 (v3 2023-10-23、ライセンス表示は nonexclusive-distrib。確認日 2026-12-15)
- 要旨 (ACL abstract の確認済み内容): 従来の retrieve-then-read に対し Rewrite–Retrieve–Read を提案。retriever と reader (black-box LLM) を凍結し、検索クエリ自体を適応させる。小規模言語モデルを trainable rewriter とし、reader のフィードバックで強化学習する。open-domain QA と multiple-choice QA で評価し、一貫した改善を報告。
- 公開コードの検証結果:
  - ACL ページ (2026-12-15 時点) には公式コード欄の表示を確認できなかった。Papers with Code 的な公式紐付けも本調査では確認できていない。
  - 非公式の再実装として `xbmxb/RAG-query-rewriting` (star 約 230、確認日 2026-12-15) が存在し、README が同論文を引用している。ただしライセンス表示・保守状態・論文との等価性は未検証であり、**依存・再利用の対象にしない**。参考資料 (着想の具体化例) に留める。
  - よって「援用可能なモジュール」としての確定済み公式実装はなし、と記録する (未検証ではなく検証済みの不在)。
- 依存・ライセンス・導入コスト:
  - 論文自体は ACL (2016 年以降は CC-BY 4.0 が原則) で読めるが、コード再利用のライセンスは該当公式物がないため評価不能。第三者コードのライセンスは個別確認が必要で、現時点では確認していない。
  - 手法の実行コスト: (a) プロンプト書き換えのみなら LLM 1 呼び出し/クエリで済む、(b) trainable rewriter の RL は学習データ・報酬設計・計算資源が必要で Phase 1 の範囲を超える。
- 再利用可能な研究手法:
  - 中核原則: 検索エンジン (本研究では Spotlight) をブラックボックスとして固定し、入力・クエリ側だけを最適化する分離。以降の全設計 (adapter 固定・strategy 可変) の根拠。
  - プロンプトによる書き換えの出発点: 論文の (1) 段階 (LLM にクエリを書かせる) は Phase 1B の proposer の最小形に対応。
  - 評価視点: 下流 reader の応答正否ではなく、本研究では候補取得 (retrieval coverage) を指標化する点が異なる。論文の報酬設計はそのまま使えない。
- 採用判断: **原則を全面的に採用し、RL による rewriter 学習は Phase 1 では採用しない**。
  - 採用理由: plan.md §5 の独立変数 (入力情報・クエリ生成・演算子等) を固定検索器の下で比較するという研究設計と一致する。初期コスト最小で検証可能。
  - 代替案: (a) 初日から RL rewriter を学習する、(b) 書き換えを捨てて人手クエリのみで進める。(a) は Spotlight の試行コスト・報酬の疎さに対して時期尚早、(b) は RQ3 (自律最適化は従来探索を上回るか) に答えられない。
  - トレードオフ: プロンプト書き換えだけでは語彙選択の体系的改善に限界があり得る。その場合は Phase 4 で RL/蒸留を再検討するが、その判断は Phase 1–2 の定量結果を条件とする (詳細は implementation-plan のゲート条件)。

## 3. Query2doc — Query Expansion with Large Language Models (Wang et al., EMNLP 2023)

- 論文: Wang, L. et al. (2023). *Query2doc: Query Expansion with Large Language Models*. EMNLP, pp. 9414–9423.
  - ACL: https://aclanthology.org/2023.emnlp-main.585/ (DOI: 10.18653/v1/2023.emnlp-main.585、確認日 2026-12-15)
  - arXiv: https://arxiv.org/abs/2303.07678 (v2 2023-10-11、ライセンス表示 CC-BY 4.0、確認日 2026-12-15)
  - Microsoft Research 出版ページ: https://www.microsoft.com/en-us/research/publication/query2doc-query-expansion-with-large-language-models/ (確認日 2026-12-15)
- 要旨 (ACL/arXiv の確認済み内容): few-shot プロンプトで LLM に擬似文書 (pseudo-documents) を生成させ、元クエリに連結して拡張する。sparse (BM25) と dense の双方を改善し、fine-tuning なしで MS-MARCO・TREC DL 上 BM25 を 3–15% 改善と報告。dense は連結に `[SEP]`、sparse は元クエリ反復 + 擬似文書連結という結合則が論文・デモの説明にある。
- 公開コードの検証結果:
  - Papers with Code ページ (確認日 2026-12-15) では "No GitHub repositories linked yet" と表示され、公式実装の紐付けを確認できなかった。
  - 非公式実装・デモとして `nyatinte/query2doc-demo` (MIT License 表示、GPT-3.5 使用デモ、確認日 2026-12-15)、`ls3-lab/QueryGym` 内 `querygym/methods/query2doc.py` (連結則 `query_repeat_plus_generated`、既定反復 5 回の記載あり、確認日 2026-12-15) が存在する。いずれも研究用ハーネスとしての再利用には等価性・保守の検証が必要であり、**本研究の依存にはしない**。着想・結合則の参考に留める。
- 依存・ライセンス・導入コスト:
  - 論文自体は CC-BY 4.0 (arXiv 表示) で利用可能。コード再利用時は各実装のライセンス (例: デモは MIT 表示) を個別確認すること。現時点で本研究が取り込むコードはないため追加依存なし。
  - 実行コスト: クエリごとに LLM 擬似文書生成が 1 呼び出し増える。Phase 2 で評価する際は API Cost・latency の計測が必須 (評価設計 `documents/design/evaluation.md` に計上)。
- 再利用可能な研究手法・注意点:
  - 着想: 短く曖昧なクエリを LLM の記憶知識で補う。TREC 由来の文書間検索 (document-to-document) では入力文書が長い点が QA と異なり、擬似文書の質・長さの制御が課題になる。
  - **適応が必要な点 (重要)**: Spotlight は密ベクトルを受け付けず、公開クエリ構文は語彙・属性・演算子の世界である。擬似文書の素朴な連結は属性指定・語数予算・候補取得件数の制約に抵触し得る。したがって本研究では「擬似文書→Spotlight 互換の検索語・属性への蒸留 (term distillation)」として適応する。素朴連結と蒸留の差は Phase 2 の比較実験で検証する。
- 採用判断: **Phase 2 の適応法として条件付き採用。Phase 1 では不採用**。
  - 採用理由: BM25 に対する改善エビデンスがあり、PRF (RM3 系) の外部知識版として位置づけられる。Phase 1 で語彙ベースライン (TF-IDF 選択) を固めた後に載せると効果の切り分けができる。
  - 代替案: (a) 初日から query2doc を全面採用、(b) LLM 拡張を捨てて PRF のみに絞る。(a) はコスト・言語依存 (日本語は TREC 英語圏外) の検証なく膨張する、(b) は LLM 知識の寄与を測れない。
  - トレードオフ: LLM 生成語は幻覚・ドメイン偏り・言語偏りを持ち込む。開発ラベルへの過適合検出のため dev/test 分離と判断カバレッジ報告が必須。日本語・混在フォーマット fixture での汎化 (RQ4) は別途検証する。

## 4. DSPy / MIPRO (Opsahl-Ong et al., 2024)

- 論文: Opsahl-Ong, K. et al. (2024). *Optimizing Instructions and Demonstrations for Multi-Stage Language Model Programs*. arXiv:2406.11695 (v1 2024-06-17、v2 2024-10-06、EMNLP 2024 採録表示。確認日 2026-12-15)。
- フレームワーク: DSPy — https://github.com/stanfordnlp/dspy (確認日 2026-12-15)。README の自己説明は "programming—not prompting—language models"、最適化対象は単一分類から RAG・エージェント loop まで。参照文書: https://dspy.ai (MIPROv2 API: https://dspy.ai/current/api/optimizers/MIPROv2/、確認日 2026-12-15)。
- 実装コード (確認日 2026-12-15):
  - `dspy/teleprompt/mipro_optimizer_v2.py` — `MIPROv2(metric, prompt_model, task_model, ..., auto={'light','medium','heavy'})`。処理は (1) bootstrap few-shot 候補生成、(2) grounded instruction 候補提案 (データ要約・プログラム要約・trace・tip を根拠化)、(3) Bayesian Optimization (Optuna) による組合せ探索。`AUTO_RUN_SETTINGS` は light {n=6, val_size=100} / medium {n=12, val_size=300} / heavy {n=18, val_size=1000}。
  - 追加依存: `optuna` は optional (`pip install dspy[optuna]`)。
- ライセンス: MIT License (GitHub 表示。確認日 2026-12-15)。
- 依存・導入コスト:
  - `pip install dspy` で導入可能。Python パッケージとしての導入は軽い。
  - 真のコストは最適化実行時: MIPRO は数百〜千件の開発評価 × 候補プログラム数 × LLM 呼び出しを要する。本研究では 1 評価が Spotlight 検索を含むため、val_size=100 でも試行数・latency・API 費が膨らむ。`auto=light` でも開発分割のサイズ・キャッシュ・重複抑制の設計が前提になる。
  - 互換性: DSPy の metric は任意の retrieval 指標関数を取れるため、Hit@100 等の決定論的関数を渡す設計にすれば evaluator 改変なしに接続可能。LLM の重み学習は本研究の MVP 範囲外 (README §3) とし、指示・例示の最適化のみを対象とする。
- 再利用可能な研究手法:
  - 多段階 LM プログラムの指示・例示を下流の検索指標で最適化する枠組み。proposer (rewriter 指示) を人が手書きし続ける代わりに、開発指標で体系探索できる。
  - 本研究への写像: DSPy program = strategy compiler + proposer の前段、metric = 開発 Hit@100 (固定)、trainset = 開発トピック。採否判定は従来通り決定論的 evaluator が行い、MIPRO は候補生成器の一つに留める (エージェントが自分を採点しない原則を維持)。
- 採用判断: **Phase 3 以降の条件付き採用。Phase 1–2 では不採用**。
  - 採用理由: LLM 書き換えが決定論的ベースライン (TF-IDF・random/grid) を上回ることが Phase 2 で確認できた場合に限り、指示最適化の費用対効果が立つ。時期尚早な導入は開発指標への過適合とコスト増を招く。
  - 代替案: (a) 初日から MIPRO 全面採用、(b) DSPy 不使用で自作ベイズ最適化、(c) 人手プロンプト改善のみ。(a) はコスト過大、(b) は不要な独自実装 (plan.md §9 の回避対象)、(c) は体系性に欠ける。
  - トレードオフ: MIPRO は開発分割内での最適化であり、sealed test への汎化は別途検証が必要。prompt_model と task_model の分離・seed 固定・log_dir 保存を再現性要件に含める (architecture/evaluation に反映)。
  - ゲート条件: Phase 2 終了時に「LLM 拡張が開発 Hit@100 で決定論的最良を有意に上回り、API 費・latency が予算内に収まる見込み」を満たした場合のみ Phase 3 へ (詳細は implementation-plan)。

## 5. PyTerrier (terrier-org/pyterrier) + ir_datasets + ir_measures

- 公開コード: https://github.com/terrier-org/pyterrier (確認日 2026-12-15)。v1.1 系 (PyPI 1.1.2 = 2026-07-19 時点表示)。
- ドキュメント: https://pyterrier.readthedocs.io/ (確認日 2026-12-15)。`pt.Experiment` による宣言的比較実験、Transformer (`>>`、`%` cutoff) パイプライン、TREC Robust 2004 実験の解説ページが存在する。
- ライセンス (確認日 2026-12-15):
  - コード: Mozilla Public License 2.0 (`LICENSE.txt`)。GitHub と PyPI の双方で MPL-2.0 表示。
  - 引用ライセンス: 使用物には Macdonald & Tonellotto, *Declarative Experimentation in Information Retrieval using PyTerrier*, ICTIR 2020 の引用が求められる (README の Citation Licence)。学術報告では引用を必須とする。
  - 互換性判断: 本研究の成果物は MIT 予定 (README §License)。PyTerrier 自体を改変・再配布せず、評価・ベースライン実行に利用する (file-based 連携中心) 限り、ライセンス衝突の主要因はない。ただし配布物に PyTerrier 由来コードを含める場合は MPL-2.0 の義務 (開示等) に従うこと。再配布前に再確認すること。
- 依存 (確認日 2026-12-15): `requirements.txt` / PyPI より — `numpy`、`pandas`、`more-itertools`、`tqdm`、`requests`、`ir_datasets>=0.3.2`、`deprecated`、`scipy`、`ir_measures>=0.4.1`、`pytrec_eval_terrier>=0.5.3`、`jinja2`、`statsmodels`、`dill`、`lz4`、`beautifulsoup4`、Java 連携は optional (`pyjnius>=1.4.2`、`pyterrier[all]`)。Python >=3.9。macOS でも `pip install 'pyterrier[all]'` が案内されているが、Java (JAVA_HOME) 要否は環境依存。
- 関連: `ir_measures` (https://github.com/terrierteam/ir_measures、Apache-2.0 表示、確認日 2026-12-15。`pip install ir-measures`、計算エンジンは `pytrec-eval-terrier`) は PyTerrier の評価指標計算の実体の一つ。本研究でも指標計算の委譲先候補とする。
- 再利用可能な研究手法・モジュール:
  - 比較実験の型: `pt.Experiment([bm25, monot5], topics, qrels, [nDCG@10, AP@100])` の宣言形。ベースライン (BM25、TF-IDF) と候補戦略を同一 topics/qrels・同一指標で比べる枠組みは本研究の evaluator の範とする。
  - データセット橋渡し: `pt.get_dataset('irds:trec-robust04')` / `ir_datasets.load("trec-robust04")` による topics (title/description/narrative)・qrels 取得。Huston & Croft 2014 の 5-fold 分割定義が `ir_datasets` コード内に存在する (dev/test 分割の参考実装)。
  - 外部参照検索器: Terrier BM25 / TF-IDF を Spotlight とは別の情報・計算条件で動く参照系として用いる (README §7 の注意: 情報可用性・索引・計算の差を明示し、Spotlight が BM25 に一致すべきという前提を置かない)。
  - クエリ拡張・学習順位付け・dense 検索等の Transformer 例は本研究の compiler/proposer の対照設計の参考になる。
- 採用判断: **評価・ベースライン層で採用。Spotlight 検索本体の実装には使わない**。
  - 採用理由: TREC 系の topics/qrels 取得・指標計算・有意差検定 (`scipy`、`statsmodels` 同梱) を自作すると再現性・保守の負債になる。plan.md §9 の再利用優先に合致。
  - 代替案: (a) 指標計算の完全自作、(b) `trec_eval` 直呼び、(c) Spotlight を PyTerrier Transformer として包む。(a)(b) は `ir_measures` の標準化 (measure 名・rel 閾値の明示) を失う。(c) は Spotlight の OS 所有索引・順序意味の不確かさ・read-only 制約と相性が悪く、v1 では見送る。
  - トレードオフ・制約: Java 依存は導入摩擦 (特に隔離環境・CI)。v1 では Java 必須の Terrier 索引を必須にせず、BM25/TF-IDF 参照系は `scikit-learn` 等の軽量実装または事前構築 index の file-based 利用も許す (evaluation/implementation-plan に選択肢として残す)。PyTerrier のバージョン・Java 有無は再現性メタデータに記録する。
- 未検証・要確認: 本研究の実行環境 (macOS 版・Python 版) での `pyterrier[all]` 導入可否は Phase 0 では未検証。Phase 2 開始前の doctor 項目として切り出す。

## 6. TREC Robust04 と Apple クエリ構文 (基盤情報の検証)

### 6.1 TREC Robust04 (ベンチマークの土台)

- ir_datasets 文書: https://ir-datasets.com/trec-robust04.html および https://ir-datasets.com/disks45.html (確認日 2026-12-15)。
- 検証済み事実:
  - 対象は TREC Disks 4/5 由来のニュース記事。`trec-robust04` は deprecated 表示で、後継として `disks45/nocr/trec-robust-2004` の利用が推奨されている。後継側の文書数は 528,155 件表示。
  - topics は 250 件、TrecQuery は (query_id, title, description, narrative)。qrels は深い判定 (deep judgments)。5-fold 分割 (Huston & Croft 2014) が `ir_datasets` コードに定義済み。
  - **利用条件 (重要)**: TREC Disks 4/5 は NIST との agreement が必要で著作権物のため研究利用に限定される。`~/.ir_datasets/...` 配下に FBIS/FR94/FT/LATIMES を配置する運用。制限データをリポジトリに格納しない (preparation scripts + manifests のみ保存) 方針はこの条件から要請される。
  - PyTerrier 側の Robust04 実験解説・`irds:trec-robust04` 取得例が文書化されている。
- 本研究での扱い: 英語ベンチマークの土台として採用するが、そのまま全量を Spotlight に載せるのではない。著作・配布条件を守るため、Robust 由来の **文書間関連 (document-to-document relevance) の導出・分割・スナップショット化** の手順をスクリプト+manifest として保存し、隔離コーパスの実体はライセンス上許容される範囲の合成・公開データで再現可能にする。詳細は experiment-protocol / evaluation。
- 未検証: Kaseifu の 100-input pilot (condition A) の導出スクリプト現物は本 Phase 0 では未入手・未検証。Phase 2 で「comparable to the Kaseifu benchmark; reuse or reproduce its documented derivation」とあるため、導出文書の有無を Phase 2 開始条件 (ゲート) にする。

### 6.2 Apple File Metadata Query Expression Syntax (Spotlight 構文の一次情報)

- 文書: *File Metadata Query Expression Syntax* (File Metadata Search Programming Guide 内)。https://developer.apple.com/library/archive/documentation/Carbon/Conceptual/SpotlightQuery/Concepts/QueryFormat.html (確認日 2026-12-15。表示上は 2011-09-28 更新の archive 文書)。
- 検証済み事実 (compiler 設計の根拠):
  - 基本形 `attribute == value`、比較演算子 `==, !=, <, >, <=, >=, InRange(...)`。`<,>,<=,>=` は数値・日付のみ。
  - 比較修飾子 `[c]` (case-insensitive)、`[d]` (diacritic-insensitive)。`==[c] "*Paris*"` 等の例が明記。
  - ワイルドカード `*` (複数文字)、`?` (単一文字)。前方・後方・部分一致の例が明記。
  - 論理結合は C 風 `&&` (AND)、`||` (OR)、丸括弧によるグルーピング。
  - 日時変数 `$time.now/today/yesterday/this_week/this_month/this_year/iso(...)`。クエリ実行開始時に固定される注意書きあり。
- 本研究での扱い: compiler が生成してよい構文の allow-list の根拠とする。順序・スコアリングの内部仕様は当該文書の範囲外であり、ランキング推測の根拠にしない (plan.md §3 の禁止事項に対応)。
- 未検証: 現行 macOS での属性名 (`kMDItemFSName`、`kMDItemTextContent` 等) の可用性・`mdfind` の振る舞い・Finder UI 順序と CLI 順序の関係は、実機 probe (Phase 1A) で検証する。本書では断定しない。

## 7. ベースライン手法の整理 (BM25 / TF-IDF / random / grid / PRF)

- BM25・TF-IDF: 外部参照検索器として採用。PyTerrier/Terrier 由来または軽量実装のいずれでもよいが、同一 topics/qrels・同一指標で比較すること。Spotlight との情報条件差 (全文索引の有無・形態素処理・索引完全性) を明示し、優劣の断定に使わない (README §7 の注意を継承)。
- random search / grid search: 最適化の対照条件として必須 (RQ3 のため)。LLM 提案の価値を測るには同一予算 (同一試行数・同一 strategy 空間・同一開発指標) での比較が不可欠。autoresearch 流の keep/discard と同一 ledger に載せる。
- PRF (RM3-inspired): Phase 2 で query2doc と並ぶ拡張候補。README §3 の通り exact RM3 等価を主張せず、accessible documents からの語抽出として適応する。query2doc (外部知識) と PRF (検索結果内知識) の対照は Phase 2 比較表の必須行とする。
- 訓練済み ranker (monoT5 等) の導入は Phase 1–2 の範囲外。再順位付けで候補集合を変えられないこと (Hit@1 ≤ 候補 Hit@K の上限関係) を評価設計に明記し、候補取得の改善を主対象に据える。

## 8. ライセンス・依存・コストの総括表

| 項目 | ライセンス (確認日時点) | 依存 | 本研究でのコスト |
|---|---|---|---|
| autoresearch | MIT (GitHub 表示) | Python>=3.10、torch==2.9.1 他。利用時は LLM API 別途 | コード依存なし。LLM API 費のみ (試行上限で統制) |
| Query Rewriting 論文 | ACL 閲覧可 (2016 年以降 CC-BY 4.0 原則)。arXiv 版 nonexclusive-distrib 表示 | 公式再利用コードなし | プロンプト書き換え分の LLM 費のみ |
| Query2doc 論文 | arXiv CC-BY 4.0 表示 | 公式再利用コードなし (非公式は MIT 等まちまち・個別確認要) | 擬似文書生成の LLM 費 + latency (Phase 2 で計測) |
| DSPy | MIT (GitHub 表示) | `pip install dspy`、MIPROv2 は optional `optuna` | 導入は軽量。実行は数百〜千評価×LLM 呼び出しで高額化し得るため Phase 3 条件付き |
| PyTerrier | MPL-2.0 + 引用ライセンス (ICTIR 2020 引用必須) | Python>=3.9、Java は optional (pyjnius)。ir_datasets/ir_measures 同梱 | Java 有無で導入摩擦。v1 は file-based 連携で回避可 |
| ir_measures | Apache-2.0 表示 | `pytrec-eval-terrier` | 軽量 |
| ir_datasets / Robust04 実体 | データは NIST agreement・研究利用限定。頒布不可 | ディスク実体は各実行環境で用意 | 法務・調達コスト (時間がかかる)。準備スクリプトのみ repo 保存 |
| Apple クエリ構文文書 | Apple Developer archive 文書 (2011-09-28 更新表示) | なし (構文仕様) | なし。ただし現行 OS での検証は Phase 1A で実施 |

## 9. 検証できなかったこと・リスク (正直な記録)

1. Query Rewriting / Query2doc の公式実装コードは、ACL・arXiv・Papers with Code・Microsoft Research の公開面からは確認できなかった (2026-12-15 時点)。第三者実装は存在するが、等価性・ライセンス・保守の検証はしていない。よって Phase 1–2 では論文の着想のみを採用し、コード持ち込みは行わない。
2. 現行 macOS での Spotlight 属性・演算子の実効性、CLI と Finder UI の順序関係、関連性スコア API の有無は未検証。Phase 1A の probe で検証する。それまでは順序を観測事実としてのみ扱う。
3. PyTerrier の実行環境での導入可否 (Java 含む)、Robust04 実体の入手時期は未確定。implementation-plan のゲート条件に切り出した。
4. star 数・ベンチマーク数値 (BM25 +3–15% 等) は論文・README の報告値であり、本研究の Spotlight 条件での再現を保証しない。効果は開発分割で再測定する。
5. Kaseifu pilot の数値 (BM25 44%、TF-IDF 40%、Spotlight 16%、Kaseifu Discovery 14%) は README §1 の歴史的 end-to-end 結果であり、統制比較ではない。本研究のベースラインは再測定し直す (evaluation に明記)。

## 10. 出典 (アクセス日つき)

- Karpathy, A. autoresearch repository. https://github.com/karpathy/autoresearch — README / `program.md` / `pyproject.toml` を確認。アクセス日 2026-12-15。
- Ma, X. et al. (2023). Query Rewriting in Retrieval-Augmented Large Language Models. ACL Anthology. https://aclanthology.org/2023.emnlp-main.322/ — DOI 10.18653/v1/2023.emnlp-main.322。アクセス日 2026-12-15。arXiv 版 https://arxiv.org/abs/2305.14283 (v3)。アクセス日 2026-12-15。
- Wang, L. et al. (2023). Query2doc: Query Expansion with Large Language Models. ACL Anthology. https://aclanthology.org/2023.emnlp-main.585/ — DOI 10.18653/v1/2023.emnlp-main.585。アクセス日 2026-12-15。arXiv 版 https://arxiv.org/abs/2303.07678 (v2、CC-BY 4.0 表示)。アクセス日 2026-12-15。Microsoft Research 出版ページ https://www.microsoft.com/en-us/research/publication/query2doc-query-expansion-with-large-language-models/。アクセス日 2026-12-15。
- Opsahl-Ong, K. et al. (2024). Optimizing Instructions and Demonstrations for Multi-Stage Language Model Programs. arXiv:2406.11695 (v2)。https://arxiv.org/abs/2406.11695 — アクセス日 2026-12-15。MIPROv2 実装 https://github.com/stanfordnlp/dspy/blob/main/dspy/teleprompt/mipro_optimizer_v2.py、文書 https://dspy.ai/current/api/optimizers/MIPROv2/。DSPy リポジトリ https://github.com/stanfordnlp/dspy (MIT 表示)。いずれもアクセス日 2026-12-15。
- PyTerrier. https://github.com/terrier-org/pyterrier (MPL-2.0 + Citation Licence 表示)。文書 https://pyterrier.readthedocs.io/。PyPI https://pypi.org/project/pyterrier/ (1.1.2)。`requirements.txt`。いずれもアクセス日 2026-12-15。
- ir_measures. https://github.com/terrierteam/ir_measures (Apache-2.0 表示)。文書 https://ir-measur.es/。アクセス日 2026-12-15。
- ir_datasets Robust04 文書 https://ir-datasets.com/trec-robust04.html、Disks4/5 文書 https://ir-datasets.com/disks45.html、NIST TREC Browser https://pages.nist.gov/trec-browser/trec13/robust/data/。アクセス日 2026-12-15。
- Apple. File Metadata Query Expression Syntax. https://developer.apple.com/library/archive/documentation/Carbon/Conceptual/SpotlightQuery/Concepts/QueryFormat.html (archive、2011-09-28 更新表示)。アクセス日 2026-12-15。
- README の歴史的数値・ロードマップの出典: 本リポジトリ `README.md` (§1, §3, §10)。Kaseifu 本体 https://github.com/routeflags/kaseifu (README 記載のリンクを転載。内容の検証は Phase 0 範囲外)。

---

*本書は Phase 0 の調査記録であり、実装コードを含まない。設計への反映は `documents/design/*`、`documents/plans/implementation-plan.md` を参照。*
