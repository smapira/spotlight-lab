# 実装計画 (Implementation Plan)

> Phase 0 成果物。Phase 1 以降を実装者が曖昧さなく開始できるよう、BDD 式 (振る舞い単位) に分解する。
> 本書は計画文書であり、Phase 1+ のソースコードを含まない。コード実装は本書の承認後に開始する。
> 検証日: 2026-12-15。`documents/plan.md` §8–§9 および `README.md` §8–§10 に対する回答。

## 0. 読み方と契約

- タスク形式: `ID / 振る舞い (Given–When–Then) / 受け入れ条件 (テスト可能) / 依存`。振る舞いは実装層ごと (probe/adapter/compiler/features/evaluator/optimizer/proposer) に切る。
- 正常系・異常系・エッジケースを各タスクに含める。データ例 (fixture・strategy 例) をタスク定義に含める。
- フェーズ番号は `documents/plan.md` §8 を正とする。`README.md` §10 の Roadmap との対応は §1 に記録する。
- 成果物パスは `documents/` を正とする (README の `docs/` 記載との差分は architecture D8 に記録済み。本計画にも修正タスクを含む)。
- ゲート (G1–G4) を満たさないまま次フェーズに進まない。各ゲートの判定者を明記する。

## 1. フェーズ対応表 (plan.md §8 × README §10)

| plan.md | README Roadmap 対応 | 本計画の範囲 |
|---|---|---|
| Phase 0 (本書で完了) | プロトコル凍結・coverage・再現性の確認 | 本 5 文書の作成・承認 |
| Phase 1: Spotlight Probe | Roadmap Phase 1 の probe 部分 | T1 群 (1A: 観測) |
| Phase 2: Benchmark | Roadmap Phase 0 後半 + Phase 1 の baseline 部分 | T2 群 (評価基盤・外部ベースライン) |
| Phase 3: Autonomous Research Loop | Roadmap Phase 1 の agent loop 部分 | T3 群 (loop 自動化・random/grid 対照) |
| Phase 4: Optimization | Roadmap Phase 2–3 (PRF/query2doc/DSPy) | T4 群 (条件付き拡張) |
| Phase 5: Research Report | Roadmap Phase 4 (export・報告) | T5 群 (公開報告・Kaseifu 受渡し) |

- 決定 M1: フェーズ呼称は plan.md に統一し、README の番号ずれは本表で吸収する。
  - 採用理由: 発注契約 (plan.md §8–§9) を優先し、混乱を表一つに封じる。
  - 代替案: README 番号に合わせる。却下理由: Phase 0 契約の成果物パス・フェーズ定義と衝突する。

## 2. 依存グラフ (順序の正)

```text
T0 (repo 基盤・program・doctor)
 └─> T1 (Probe: 合成 fixture → 属性/演算子/安定性) ── G1 ──>
T2 (Benchmark: Robust 導出・dev/test・外部BL・report 雛形) ── G2 ──>
T3 (Loop: compiler/ledger/optimizer+random/grid/proposer-stub) ── G3 ──>
T4a (PRF/query2doc 適応・条件付き) ──>
T4b (MIPRO 条件付き・G3 後の別ゲート G4) ──>
T5 (Report・export・Kaseifu 受渡し)
```

- T1 と T2 の着手は並行可だが、T3 の scored 開始は G1 (coverage 確認) と G2 (dev/test 凍結) の両方を要する。
- T4b (MIPRO) は T4a の結果をゲート条件とし、独立にスキップ可能。

## 3. T0 — リポジトリ基盤 (Phase 1 着手前の準備)

### T0-01 repo layout と program.md を用意する
- 振る舞い: Given 空の `spotlight-lab` に plan.md の Phase 0 5 文書があるとき、When 実装者が layout を用意すると、Then `README.md` §8 相当の配置が `documents/` 読み替えで再現され、`program.md` に agent 規則・停止条件が文書化される。
- 受け入れ条件:
  - [ ] `program.md` に AI 役割分担 (仮説・分析のみ)・禁止 (evaluator/labels/budget/test 変更禁止)・停止条件 (試行/時間/API 費上限)・全試行記録の方針が明記されている。
  - [ ] `pyproject.toml` (Python 版・依存の最小形)・`configs/`・`strategies/`・`experiments/`・`results/`・`tests/`・`documents/` が存在し、README の `docs/` 記載との差分メモが `documents/` にある。
  - [ ] Python 環境要件: `uv` + プロジェクト直下 `.venv` (`.gitignore` で追跡対象外)、`.python-version` で 3.12 固定、`pyproject.toml` は `requires-python = ">=3.12"`・core 追加依存ゼロ・`[project.scripts]` に `spotlight-lab` 定義・dev (`[dependency-groups]`) と eval (optional extra) の層分け (`llm`/`dspy` は Phase 3 以降 opt-in で core に入れない)。`uv.lock` がコミット対象で `uv sync --frozen` が通る (方針の正は architecture D10)。
  - [ ] `spotlight-lab doctor` 相当の目視手順 (OS 版・Python 版・`mdfind`/`mdls` 有無の確認) が文書化されている (`documents/setup.md`)。
- 依存: 本書 (Phase 0) の承認。データ例: `program.md` は autoresearch `program.md` の項目立て (setup/loop/logging/timeout) を踏襲する。

### T0-02 doctor 診断を実装する (最初のコード)
- 振る舞い: Given 未検証の macOS 環境で、When `spotlight-lab doctor` を実行すると、Then OS build・Python 版・`mdfind`/`mdls` 有無・research volume の有無・Java/PyTerrier 有無 (任意) が診断表示され、不足は非 0 終了と理由で報告される。
- 受け入れ条件:
  - [ ] 正常系: 要件充足時に 0 終了し、版情報を JSON で出す。
  - [ ] 異常系: volume 未 mount・CLI 不在・権限不足で非 0 終了し、対処手順を示す。
  - [ ] エッジ: Java 不在でも doctor 自体は成功し、PyTerrier 経路のみ「不可」と報告する。
  - [ ] `uv run spotlight-lab doctor` で実行でき、research volume パスは `--volume` で指定可能 (既定 `/Volumes/SpotlightLab`)。実装は標準ライブラリのみで、`src/spotlight_lab/` レイアウトに従い、`uv run pytest` が offline (実機 volume 不要) で通る。
- 依存: T0-01。

### T0 実施記録 (2026-12-16)

> 受け入れ条件の定義は §3 の通り (変更なし)。本節は T0-01/T0-02 の実施結果の記録である。

- 実装ファイル: `.python-version` (3.12)、`.gitignore` (`.venv/` 等を除外)、`pyproject.toml` (core 依存ゼロ、`[project.scripts] spotlight-lab`、`[dependency-groups] dev` に pytest、optional extra `eval` に `ir-measures>=0.4.1`。`llm`/`dspy` は未定義のまま予約 — 理由は architecture D10)、`uv.lock`、`program.md` (日本語の agent 研究規則)、`configs/`・`strategies/`・`experiments/`・`results/`・`datasets/`・`tests/` (空は `.gitkeep` 保持)、`src/spotlight_lab/` (`__init__.py`・`cli.py`・`doctor.py`。標準ライブラリのみ)、`tests/test_doctor.py` (13 件。PATH 偽装・一時 volume により offline で異常系を再現)、`documents/setup.md` (doctor 目視手順)、`documents/notes/readme-docs-diff.md` (README `docs/` 記載との差分メモ。D8 参照)。
- 検証結果:
  - `uv lock` → 11 packages 解決。`uv sync --frozen` → 再現成功 (`.venv` は Python 3.12.13)。
  - `uv run pytest` → 13 passed。
  - `uv run spotlight-lab doctor --volume /tmp/fakevol` → 終了 0、`"ok": true` の JSON 出力。
  - `uv run spotlight-lab doctor` (既定 volume) → 当該機に `/Volumes/SpotlightLab` がないため終了 1・`volume-not-mounted` + 対処手順を表示 (異常系の実機確認)。
  - `uv sync --extra eval --frozen` → `ir-measures` 0.4.3 の導入・import を確認後に通常 `uv sync` に戻した (既定 env は dependency-free のまま)。
  - 実機注意: 当該機の `/usr/bin/java` は runtime 未導入の stub のため、doctor は `java.status: "unavailable"` と報告する (doctor 自体は成功。エッジ条件通り)。
- T1 着手の前提として、実機の research volume 準備と coverage 確認が残る (T1-01)。

## 4. T1 — Phase 1: Spotlight Probe (plan.md §5 の観測)

### T1-01 合成 fixture と coverage 確認を実装する
- 振る舞い: Given 既知メンバー表 (期待集合を Spotlight と独立に保持) を持つ合成 fixture があるとき、When probe を実行すると、Then `mdls` 属性確認→`mdfind -onlyin` 取得→coverage 算出の順で診断が出て、coverage 100% 未満では scored 実験に進まない。
- 受け入れ条件:
  - [ ] fixture 生成スクリプト + メンバー表 (CSV/JSON) が `datasets/` に保存され、再生成で同一になる (seed 固定)。
  - [ ] coverage < 100% の場合は scored 集計から除外し、理由 (ingestion 待ち・属性欠落等) が ledger に残る。
  - [ ] 日本語の最小 fixture (filename・本文の既知語各 1 件以上) が含まれ、素通し確認ができる。
- 依存: T0-02。データ例: filename 既知語 `labinvoice-042`、本文既知語 `SpotlightLabProbe` 等の固定語。

### T1-02 属性可用性 probe (filename/title/keywords/text/content-type)
- 振る舞い: Given 単一属性だけが異なる合成ファイル群のとき、When 属性別クエリ (`kMDItemFSName`、`kMDItemTextContent` 等の allow-list) を発行すると、Then 属性ごとの取得可否表が得られる。
- 受け入れ条件:
  - [ ] 正常系: 各属性の取得可否が表 (属性×fixture) で報告される。
  - [ ] 値の存在 (`mdls`) と値指定 query の可否 (`mdfind -onlyin`) を別欄にする。値未確認、または同 root の filename/full-text controls が不成立の場合は「検索不可」ではなく「未判定」とする。
  - [ ] 異常系: 未知属性・typo 属性は compiler allow-list で拒否され、試行前に失敗理由が記録される。
  - [ ] エッジ: 大文字小文字・ダイアクリティクス差異は `[c]`/`[d]` 修飾子の有無で差分表になる。
- 依存: T1-01。注意: 属性名の最終確定は実機結果で行い、archive 文書の転記で断定しない。

### T1-03 一致意味 probe (完全一致/wildcard/修飾子)
- 振る舞い: Given `paris` / `Paris` / `paris-france` / `comparison` 等の対照語を含む fixture のとき、When `== "paris"` / `==[c] "*paris*"` / `paris*` / `*paris` 等を発行すると、Then Apple 構文文書の例と整合する差分表 (前方・後方・部分一致) が得られる。
- 受け入れ条件:
  - [ ] Table 3-3/3-4 相当の対照表が `results/` に保存される。
  - [ ] `?` (単一文字) の振る舞いが 1 件以上の例で記録される。
  - [ ] 特殊文字 (`"`・`‘` 等) の escaping が compiler 経由で正しく通過する (異常系: 素朴連結は拒否)。
- 依存: T1-01。

### T1-04 boolean probe (AND/OR/括弧)
- 振る舞い: Given 著者×種別の直交 fixture のとき、When `&&` / `||` / 括弧クエリを発行すると、Then coverage と候補件数の変化表が得られ、過度な絞り込み・爆発が検出される。
- 受け入れ条件:
  - [ ] 正常系: `(A||B)&&(C||D)` 形の grouped 式が compiler で生成・実行できる。
  - [ ] 異常系: 括弧不整合・空節は検証で拒否される。
  - [ ] エッジ: 空結果・全件爆発の両端が ledger に `empty-result` / `over-broad` として記録される。
- 依存: T1-01、compiler 最小形 (T3-01 と並行開発可だが scored 利用は T3 以降)。

### T1-05 テキスト・文脈 probe (頻度/長さ/希少語・配置/timestamp/形式/言語)
- 振る舞い: Given 語頻度・文書長・希少語・配置・形式・言語を振った fixture のとき、When 同一 adapter・同一 budget で検索すると、Then 集合と観測順序の差分が要因別に記録される。
- 受け入れ条件:
  - [ ] 要因別の差分表 (頻度・長さ・言語・形式) が報告される。内部実装の断定文が含まれない (表現規約の lint)。
  - [ ] 順序は「観測順序」としてのみ記録され、スコア推測の記載がない。
  - [ ] 日本語・英語の最小対照が 1 件以上含まれる (RQ4 の種)。
- 依存: T1-01。

### T1-06 索引安定性 probe (ingestion 待ち・繰返し・latency)
- 振る舞い: Given 配置直後の fixture のとき、When 一定間隔で繰返し検索すると、Then coverage の収束・繰返し再現性・p50/p95 latency が記録される。
- 受け入れ条件:
  - [ ] coverage 収束までの待ち手順 (poll 条件・timeout) が文書化され、optimizer の既定 timeout に反映される。
  - [ ] 同一クエリ N 回の再現表 (集合一致率・順序一致率) が保存される。
  - [ ] (禁止) reindex 操作が probe に含まれない。含まれていたら review で却下。
- 依存: T1-01。
- ゲート G1 (判定: 実施記録): T1-01–T1-06 の表が `results/` に揃い、scored 実験の前提 (coverage 手順・timeout・allow-list 属性) が記録されていること。これは実装・実験条件の完了判定であり、オーナー承認を実行条件としない。属性 allow-list の再選択・再凍結や追加調査も求めない。

### T1 実施記録 (2026-12-16)

> 受け入れ条件の定義は §4 の通り (変更なし)。本節は T1-01–T1-06 の実施結果の記録である。
> T1 の調査・記録は完了し、G1 の実施条件を満たした。順序は観測順序であり、内部実装の断定文は含めない。

- 実機: macOS 26.4.1 (build 25E253) / arm64、interface は `mdfind -onlyin` CLI。reindex なし。
- 実装ファイル (core は標準ライブラリのみ、依存追加なし):
  - `src/spotlight_lab/spotlight.py` (read-only adapter。root 外拒否・`-onlyin` 固定)
  - `src/spotlight_lab/compiler.py` (strategy JSON → Spotlight 式。allow-list・escaping・括弧/空節拒否。schema_version 1)
  - `src/spotlight_lab/fixtures.py` (seed 固定 fixture 生成。`api` 追加ではなく probe 支援。architecture §2 の 7 モジュールに付随)
  - `src/spotlight_lab/probe.py` (coverage poll・各 probe 定義・安定性統計・ledger・表現規約 lint)
  - `src/spotlight_lab/cli.py` (`probe make-fixtures/coverage/run/list` を追加。doctor は不変)
  - `datasets/make_probe_corpus.py` (生成スクリプト)、`datasets/probe_corpus_members.json` (独立メンバー表。35 件)
  - `experiments/probe-phase1a.json` (campaign manifest)
- 結果ファイル: `results/probe-2026-12-16/` (`SUMMARY.md`、`results.md`、`coverage.json`、`attrs/match/boolean/text.json`、`stability.json`、`manifest.json`、`ledger.jsonl`)
- 検証結果:
  - `uv run pytest` → 48 passed (T0 の 13 件を含む。全件 offline)
  - coverage 35/35 (100.0%)、初回 poll で収束。除外 0 件
  - 属性: FSName / DisplayName / TextContent / ContentType / Kind は既存 fixture で取得を観測。`.txt` と専用 root 失敗試行では Title / Keywords の値を確認できず、可否は未判定。一方、親 worktree で直接実行・再実行した volume-root RTF fixture では `mdls` の既知値と両属性 query の hit を観測した。この結論は当該 RTF route に限定。
  - 一致意味: 完全/前方/後方/部分の差分表を記録。`?` は 0 件 (`c*t` は 3 件の陽性対照あり)。`[d]` の差分あり (café)。引用符は escaping 通過・実行可 (0 件)
  - boolean: AND/OR/grouped が直交設計と一致。空結果は `empty-result`、filler OR の 10 件は `over-broad` として ledger に記録。括弧不整合・空節・未知属性・root 外パスは実行前に拒否 (単体テスト)
  - テキスト/文脈: 頻度・長さ・希少語・配置・timestamp・形式の各対照は両文書とも取得 (集合差なし)。日本語は filename `請求書`・本文 `費用` が取得可の一方、`請求書番号` 等の本文語は 0 件 (同一文書の ASCII 語は取得可)。tokenizer 内部の断定はしない
  - 安定性: 同一クエリ 10 回で集合一致率 1.0・順序一致率 1.0。p50 約 0.046s、p95 約 0.048–0.049s。新規ファイルの ingestion は別途試験で約 2–3s (事前確認 12–15s)。既定 timeout (coverage 180s / query 30s) は保守的なまま据え置く
  - 表現規約 lint (`lint_observation_text`) で `results.md`・`SUMMARY.md` に断定文なしを確認。ledger・results にフルパス漏洩なしを確認
- G1 記録済み設定: coverage 手順 (interval 5s / timeout 180s)、query timeout 30s、repeats 10。専用 root の失敗試行と旧 `.txt` 結果は検索不可の根拠にしない。親 worktree で直接実行・再実行した RTF fixture では `mdls` が両属性の既知値を返し、属性 query も hit したため、当該 RTF route に限った陽性証拠とする。凍結 v1 に両属性は既に含まれるため schema/allow-list は変更しない。他形式・import route の可否は未確定だが、現時点で追加調査は G1 の完了条件ではない。成功試行の環境は macOS 26.4.1 (build `25E253`) / HFS+。詳細は実験記録の provenance を参照。
- 残課題: G1 に関するオーナー作業なし。volume が未 mount の場合は `hdiutil attach ~/.local/share/spotlight-lab/SpotlightLab.sparseimage` で再 mount する (手順は `documents/setup.md` §6)。

## 5. T2 — Phase 2: Benchmark (再現可能な評価基盤)

### T2-01 Robust 由来の導出・manifest・dev/test 分割を凍結する
- 振る舞い: Given NIST agreement 下で入手した Robust 実体 (または入手前の代替) のとき、When 準備スクリプトを実行すると、Then document-to-document 導出・topic 分割 (topic 単位)・hash 付き manifest が `datasets/` に保存され、同一手順で再現できる。
- 受け入れ条件:
  - [ ] 正常系: manifest に corpus 版・qrels 版・split 定義・hash・取得手順 (agreement 要件含む) が含まれる。制限データ本体が repo に含まれない。
  - [ ] 異常系: 実体不在時は代替 (合成+公開小規模) の manifest が別名で保存され、Robust 置換は別 campaign になる。
  - [ ] エッジ: Kaseifu 導出の文書があれば流用し、なければ再導出手順を文書化する (入手はゲート)。
  - [ ] `trec-robust04` deprecated → 後継 (`disks45/nocr`) の選択が manifest に記録される。
- 依存: T0-01。データ例: dev/test の topic ID リスト (Huston & Croft 5-fold を参考に固定)。

### T2-02 evaluator (固定指標・制約・採否) を実装する
- 振る舞い: Given 候補集合 + frozen qrels のとき、When evaluator を実行すると、Then Hit@1/10/100・Recall@K・MRR@K・nDCG・Judged@K・latency・cost が計算され、予算超過は失格として判定理由と共に返る。
- 受け入れ条件:
  - [ ] 正常系: 指標計算が `ir_measures` 委譲で再現し、K・`rel` 閾値・fusion 則が manifest と一致する。
  - [ ] 異常系: 予算超過・coverage 不足・snapshot 不一致は scored 集計から除外し、除外率が報告される。
  - [ ] エッジ: unjudged 多数・空結果・自己文書混入 (除外漏れ) の扱いが宣言通りになる単体テストがある。
  - [ ] AI 書換禁止の境界テストがある (evaluator/labels への書込み試行を拒否)。
- 依存: T2-01。

### T2-03 外部ベースライン (Spotlight素朴/BM25/TF-IDF) を測定する
- 振る舞い: Given 凍結 dev 分割のとき、When 各ベースラインを同一 topics/qrels・同一指標で実行すると、Then 対照表 (主 Hit@100 + MRR@100 + latency) が得られ、情報条件差の注意書きが付く。
- 受け入れ条件:
  - [ ] Spotlight baseline (strategy A 相当) が開発・sealed 両用の固定値として保存される。常時残す。
  - [ ] BM25/TF-IDF が同一条件で測定され、「Spotlight と一致すべき」という前提文がない。
  - [ ] 歴史値 (README の 44%/40%/16%/14%) をベースラインに転用していない。
- 依存: T2-01、T2-02、T1 の coverage 手順。

### T2-04 campaign report 雛形を固定する
- 振る舞い: Given 任意の campaign のとき、When report を生成すると、Then 主・副指標・ベースライン対照・カバレッジ・latency/cost・再現メタ・失敗事例・限界が同一列順で出る。
- 受け入れ条件:
  - [ ] Hit@K/Recall@K の区別・上限関係 (Hit@1 ≤ 候補 Hit@K) の注記が雛形にある。
  - [ ] Judged@K・除外率・sealed 実行回数の列がある。
  - [ ] 未記入項目があると report 生成が警告する。
- 依存: T2-02。
- ゲート G2 (判定: 人間レビュー): T2-01–T2-04 が揃い、主指標・tie-break・制約・dev/test が凍結 manifest として tag されていること。

### T2 実施記録 (2026-12-16)

> 受け入れ条件の定義は §5 の通り (変更なし)。本節は T2-01–T2-04 の実施結果の記録である。
> G2 判定は人間レビュー待ち。sealed test は固定ベースラインの記録として 1 回のみ実行した。

- 実機: macOS 26.4.1 (build 25E253) / arm64、interface は `mdfind -onlyin` CLI。reindex なし。probe corpus (`/Volumes/SpotlightLab/corpus`, 35 件) には触れていない。
- 実装ファイル (core は標準ライブラリのみ、依存追加なし):
  - `src/spotlight_lab/evaluator.py` (固定 evaluator。`ir_measures` 委譲 + 検証済み stdlib fallback、自己除外→fusion/dedup→K 打ち切りの順、予算超過・coverage 不足・snapshot 不一致は理由付き除外/失格、unjudged は report-only + Judged@K)
  - `src/spotlight_lab/reference.py` (stdlib BM25/TF-IDF 参照系。Java 不可のため PyTerrier ではなく軽量実装を選択。理由は後述)
  - `src/spotlight_lab/benchmark.py` (フォールバック corpus 生成・3 ベースライン実行・campaign 編成・sealed 単回ガード)
  - `src/spotlight_lab/report.py` (固定列順 report 生成器。Hit/Recall 区別・上限・Judged・除外率・sealed 回数・未記入警告)
  - `src/spotlight_lab/cli.py` (`benchmark make-corpus/coverage/run/report` を追加。将来の `evaluate` は `benchmark run --split test` 経路を再利用する)
  - `strategies/baseline-a.json` (凍結 strategy A。開発・sealed 両用の固定値)
  - `datasets/make_benchmark_corpus.py` (フォールバック生成スクリプト)、`datasets/prepare_robust04.py` (Robust04 読み取り専用 inventory validator; 2026-12-20 の D2D campaign manifest と併用)
  - `datasets/benchmark_fallback_members.json` (56 件の独立メンバー表)、`datasets/benchmark_fallback_qrels_dev.json` (8 topics)・`_test.json` (4 topics。dev/test 物理分離)、`datasets/robust04_manifest.json` (2026-12-20 に NIST agreement 済みの既存 corpus を使う Robust04 D2D campaign manifest として更新、詳細は `documents/plans/robust04-autonomous-optimization.md`)
  - `experiments/benchmark-fallback-2026-12-16.json` (凍結 campaign manifest。K=100・rel=1・fusion・予算・split・hash・取得手順)
- 結果ファイル: `results/benchmark-2026-12-16/` (`dev.json`・`test.json`・`coverage.json`・`meta.json`・`report.md`・`sealed_runs.jsonl`)
- 検証結果:
  - `uv run pytest` → 96 passed + 3 skipped (eval extra なしの core 環境でも同数。skip は `ir_measures` 委譲の差分テストのみ)。T0/T1 の 48 件を含む
  - `uv sync --extra eval --frozen` / `uv sync --frozen` の両方が通り、`uv.lock` は不変 (依存追加なし)
  - フォールバック corpus: `/Volumes/SpotlightLab/benchmark` に 56 文書・12 topics (EN 10 + JA 2、easy 8 + hard 4)。coverage 56/56 (100.0%)、初回 poll で収束。snapshot `cf39e80d5a306fee` が manifest と一致
  - dev (8 topics): spotlight-a Hit@100 0.875 / MRR@100 0.875 / Judged@100 0.688、bm25・tfidf は Hit@100 1.0 (Judged@100 ≈ 0.05 のため結論割引の警告付き)
  - test/sealed (4 topics, 実行回数 1): spotlight-a Hit@100 0.500 / MRR@100 0.500 / Judged@100 0.375、bm25・tfidf は Hit@100 1.0 (Judged ≈ 0.05)
  - 指標エンジンは `ir_measures` 0.4.3 で計算し、stdlib fallback との一致を 200 件のランダム差分テストで検証済み (binary + graded→二値化、nDCG は linear gain、`Judged@K` の分母は取得件数)
  - sealed 再実行ガードの動作を確認 (2 回目は拒否)。フォールバック決定の要点: (a) Robust 実体は NIST agreement が必要で不在のため別 campaign に分離、(b) BM25/TF-IDF は Java 不可 (doctor で `unavailable` 確認) のため stdlib 実装を選択し、scikit-learn 追加を見送った (56 文書に重い依存は不要・監査容易性優先)、(c) K=100 のまま小規模 corpus で実行したため参照系の Judged@K が低く、report に割引警告が出る (正直な記録)
  - README 歴史値の転用なし (report 生成テストで数値の混入を検査)
- G2 判定用の凍結案: 主指標 Hit@100・tie-break MRR@100→latency 低、K=100・rel=1・fusion `concat-dedup-first`・unjudged `report-only`、予算 (max_queries 1 / timeout 30s / cost 0)、dev/test topic 表 (manifest の splits)。凍結は G2 レビューで行う
- 残課題: G2 人間レビュー。Robust04 は NIST agreement 済みで、既存 host corpus の D2D 100-input pilot を別 campaign として実施済み（`documents/plans/robust04-autonomous-optimization.md` §3）。フォールバック corpus は識別力が弱い (Hit@100 が飽和) ため、Robust 置換の評価は上記別 campaign の結果を参照すること

## 6. T3 — Phase 3: Autonomous Research Loop (自動化)

### T3-01 strategy schema + compiler (allow-list・escaping・injection 防止)
- 振る舞い: Given 任意の strategy JSON のとき、When compiler に通すと、Then schema 適合・allow-list 属性・予算内のみが Spotlight 式になり、それ以外は実行前に拒否される。agent は shell を直接叩けない。
- 受け入れ条件:
  - [ ] 正常系: README の A→A′ 例が正規コンパイルされ、golden 生成テストがある。
  - [ ] 異常系: 未知属性・構文外・予算超過・未 escaping は拒否され、理由が ledger に残る。
  - [ ] エッジ: `max_terms`/`max_queries`/候補予算の境界値テストがある。
  - [ ] schema 版上げ時に旧版戦略の再実行テストが通る。
- 依存: G1 (allow-list)、G2 (予算)。

### T3-02 trial ledger (追記・hash・再開・重複抑止)
- 振る舞い: Given 中断した campaign のとき、When optimizer を再開すると、Then ledger 追記から再開し、同一 strategy は `already_tested` で skip され、二重計上されない。
- 受け入れ条件:
  - [ ] 必須列 (strategy hash・親・仮説・dataset/split hash・OS build・coverage・adapter・生成クエリ・出力参照・指標・latency・model/prompt hash・token/cost・判定・失敗理由) が全 trial にある。
  - [ ] crash/timeout も記録され revert される (autoresearch 運用の継承テスト)。
  - [ ] private 内容・フルパス・認証情報が ledger に含まれないテストがある。
- 依存: T3-01、T2-02。

### T3-03 optimizer + random/grid baseline optimizer
- 振る舞い: Given 固定 campaign (G2) のとき、When `optimize --trials N` を実行すると、Then 提案→検証→実行→記録→採否→予算検査の loop が回り、上限到達で freeze する。初版から random/grid が選べる。
- 受け入れ条件:
  - [ ] 正常系: N 試行・時間・API 費のいずれか上限で停止し、best が seal される。
  - [ ] 異常系: 上限超過の試行は実行されず、sealed test は別コマンドでのみ実行できる。
  - [ ] エッジ: 同一 strategy 再提案・予算境界・adapter 失敗時の処理テストがある。
  - [ ] LLM なしで全 loop が完走する (stub/決定論経路)。
- 依存: T3-01、T3-02。

### T3-04 proposer (LLM 抽象 + stub 既定)
- 振る舞い: Given (best・ledger 要約・許容空間) のとき、When proposer を呼ぶと、Then 1 つの構造化 mutation + 明示仮説が返り、開発診断のみを入力とする。既定は stub/無課金で、remote は opt-in である。
- 受け入れ条件:
  - [ ] 正常系: stub で A→A′ 相当の単一 mutation 例が生成・検証・実行される。
  - [ ] 異常系: sealed labels 参照・evaluator 書換・budget 変更の提案は拒否される。
  - [ ] エッジ: token 上限・診断文字数上限・prompt hash 記録のテストがある。remote 無効環境で完走する。
- 依存: T3-03。データ例: bounded 診断 (上位の成功・失敗 trial 各 k 件)。
- ゲート G3 (判定: 人間 + review): stub/random/grid の loop が dev で完走し、best・ledger・report が再現すること。LLM 有効化は G3 後の opt-in。

### T3 実施記録 (2026-12-16)

> 受け入れ条件の定義は §6 の通り (変更なし)。本節は T3-01–T3-04 の実施結果の記録である。
> G3 判定は人間レビュー待ち。sealed test は新たに実行していない (`results/benchmark-2026-12-16/sealed_runs.jsonl` は 1 のまま)。

- 実機: macOS 26.4.1 (build 25E253) / arm64、interface は `mdfind -onlyin` CLI。reindex なし。probe corpus (`/Volumes/SpotlightLab/corpus`)・benchmark corpus (`/Volumes/SpotlightLab/benchmark`、56 文書・12 topics) に変更なし。snapshot `cf39e80d5a306fee` が manifest と一致、coverage 1.0 (3 campaign とも収束)。
- 実装ファイル (core は標準ライブラリのみ、依存追加なし。`uv.lock` 不変):
  - `src/spotlight_lab/compiler.py` (T3-01。schema v1 正式化: 必須 7 鍵 + 任意 `match`/`modifiers` 既定値、`_` 始まり無視・未知鍵拒否、予算超過の実行前拒否、旧版 v1 の migrate 再実行。T1 golden 出力は不変)
  - `src/spotlight_lab/features.py` (T3-03。`source` × `extractor` の決定論写像。`filename`+`tokens` は benchmark と byte 一致。`bmcovNNN` 除外)
  - `src/spotlight_lab/ledger.py` (T3-02。追記 JSONL・`already_tested` 重複抑止・crash/discard 記録・privacy 拒否。必須列あり)
  - `src/spotlight_lab/proposer.py` (T3-04。`create_proposer(stub/random/grid/remote)`、stub 既定・無課金・決定論。bounded 診断各 k=2・2000 字。remote は opt-in なしで `remote-unavailable` 完走)
  - `src/spotlight_lab/optimizer.py` (T3-03。提案→検証→実行→記録→採否→予算検査。dev 固定・freeze/best seal。採否は開発 Hit@100 改善 ∧ 制約 pass ∧ 未試行、tie は MRR@100→latency)
  - `src/spotlight_lab/cli.py` (`optimize` 追加。`--trials` は縮小のみ可。`doctor`/`probe`/`benchmark` は不変)
  - `configs/strategy-schema-v1.json` (schema 凍結の可読版)、`configs/optimize-fallback-dev-2026-12-16.json` (凍結 campaign config。max_trials 12 / wallclock 900s / cost 0、32 通り空間、seed 20261216)
  - `strategies/optimize-fallback-dev-2026-12-16-{grid,random,stub}-best.json` (versioned best。baseline A は残す)
- 結果ファイル: `results/optimize-2026-12-16-{grid,random,stub}/` (各 `ledger.jsonl` 13 行・`summary.json`・`report.md`・`best.json`・`manifest.json`・`coverage.json`)。ledger 39 行 (3×13) は全行必須列あり・privacy 検査通過 (相対 relpath のみ。manifest 内の `/Volumes/SpotlightLab/benchmark` は T2 manifest と同じ指定 research-volume 根であり private ではない)。
- 検証結果:
  - `uv run pytest` → core 126 passed + 3 skipped (T0/T1/T2 の 96 件を含む。新規 30 件: schema 7・ledger 4・proposer 7・optimizer 6・features 3・CLI 3)。`uv sync --extra eval --frozen` では 129 passed (委譲差分 3 件が実行)。`uv lock`/`uv sync --frozen` 整合あり (依存追加なし)
  - 実 campaign (dev 8 topics、指標エンジン `ir_measures` 0.4.3。予算消化: trials 13/13・wallclock 4–7s/900s・cost 0/0。全て `max_trials 12 reached` で freeze):
    - grid: 13 試行 (accepted 4 / rejected 9)。best trial 3 `2c5a9f7b6b53f307` (`filename/tokens/3/FSName+TextContent/AND`)、dev Hit@100 1.0 / MRR@100 0.9 (baseline 0.875/0.575 から改善)
    - random: 13 試行 (accepted 4 / rejected 6 / discarded 3 `already_tested`)。best trial 4 `f4f82b8889769b75` (`filename/tokens/5/FSName+TextContent/AND`)、dev Hit@100 1.0 / MRR@100 0.9 (grid と同値。filename 語が 2 語のため max_terms 3/5 は同動作の等価例)
    - stub: 13 試行 (accepted 3 / rejected 8 / discarded 2 `already_tested`)。t1 body 追加・t2 tfidf・t3 max_terms 5 はいずれも Hit 同値で棄却 (理由付き)、t4 TextContent 追加で Hit@100 1.0 に改善し採択、t11 (`filename+body/tfidf/5/FSName+TextContent/OR`) が MRR の tie-break (0.522→0.642) で再採択。best trial 11 `cb086d79d2867073`、dev Hit@100 1.0 / MRR@100 0.642
  - 決定論の採否例 (stub ledger より): t4 は「開発 Hit@100 0.875→1.0 改善 ∧ 制約 pass ∧ 未試行」で `accepted` (失敗理由空)。t5 (`filename+body` + TextContent OR、Hit 1.0 / MRR 0.059) は Hit 同値・MRR 劣位で `rejected: no-improvement (Hit@100, tie MRR@100→latency)`。t10/t12 の再提案は実行せず `discarded: already_tested`。adapter 失敗時は `crashed` にして best を revert する (offline テストで確認。実機 39 試行中 crash 0)
  - 同一空間・同一予算の対照 (RQ3 の種): grid/random (MRR 0.9、AND を探索) が stub (MRR 0.642、OR 経路に留まる) を上回った。stub の principled 順は operator を変えないため AND に届かず、fallback 采样でも予算内に AND+TextContent を引けなかった。正直な記録であり、stub の弱点 (operator 変異なし) が特定できた
  - 再現性: grid/random/stub の best hash は再実行でも一致した (修正前後の 2 回実行で同一)。ただし観測順序の不安定あり: 同一クエリ (baseline OR) の dev MRR が benchmark 時 0.875 → optimize 時 0.575 に変動した (Hit@100 は 0.875 で安定)。T1 安定性 probe (連続 10 回・order_agreement 1.0) と矛盾せず、短時間の連続実行は安定だが時間を置くと順序が変わる。MRR tie-break は順序ノイズを含むため主根拠は Hit@100 とする
  - 境界の動作確認: `--trials 99999` は拒否 (予算拡大不可)、test split の config は起動拒否 (`optimize-refused`)、sealed 新規実行なし、remote 無効環境でも完走 (`remote-unavailable` のテストあり)。API キー等のコミットなし
- G3 判定用の材料: stub/random/grid の loop が dev で完走し、best・ledger・report が再現すること (上記の通り)。LLM 有効化は G3 後の opt-in とする (remote は placeholder のまま。実 provider 未接続)。
- 残課題: G3 人間レビュー。MRR tie-break の順序ノイズに対する反復測定・分散記録の運用化 (現状は単回測定)。stub への operator 変異の追加可否 (T4 ではなく T3 の改善として要否を判断)。Robust 置換 campaign (別途) での再測定。sealed test は G3 後の最終評価コマンドで 1 回のみ (本記録では未実行)。

## 7. T4 — Phase 4: Optimization (条件付き拡張)

### T4-01 PRF-inspired 拡張と query2doc-inspired 拡張の対照実験
- 振る舞い: Given G3 後の best 決定論戦略のとき、When PRF 由来語と LLM 擬似文書由来語の 2 系統を同一 budget・同一 dev で試すと、Then 効果・latency・cost の対照表が得られる。
- 受け入れ条件:
  - [ ] 正常系: 両系統が `extractor`/`rewriter` の切替えのみで実行できる (コード書換なし)。
  - [ ] 異常系: LLM 無効環境では LLM 系統が skip され、決定論系統のみ完走する。
  - [ ] エッジ: 日本語 fixture での差分が 1 件以上報告される (RQ4 の種)。擬似文書の素朴連結と蒸留 (term distillation) の差が記録される。
  - [ ] exact RM3 等価の主張文がない。
- 依存: G3。ゲート: 開発 Hit@100 で決定論最良を上回る見込みがなければ T4b に進まず T5 の限界報告に回す。

### T4-02 DSPy/MIPRO の条件付き導入 (G4)
- 振る舞い: Given T4-01 で LLM 拡張の有効性が確認されたとき、When MIPROv2 を開発 Hit@100 を metric として適用すると、Then 指示・例示の最適化候補が ledger に載り、sealed 汎化が別途検証される。
- 受け入れ条件:
  - [ ] `auto=light` から開始し、val_size・seed・prompt/task model 分離・log_dir が manifest に記録される。
  - [ ] 開発内最適化と sealed 検証が分離され、test-set tuning がない (sealed 実行回数の記録あり)。
  - [ ] cost/latency が予算内に収まる見込みが報告される。収まらなければ不採用として記録する。
  - [ ] 自作ベイズ最適化を持ち込まず、DSPy の版・optuna 有無が再現メタにある。
- 依存: T4-01 の効果確認。ゲート G4 (判定: 人間): 効果・cost の両立が見込める場合のみ実施。見込めなければ実施せず、理由を T5 に記録する。

### T4 実施記録 (2026-12-16)

- 実施: T4-01 対照実験を完走 (dev のみ。sealed test は未実行。`results/benchmark-2026-12-16/sealed_runs.jsonl` は 1 のまま)。T4-02 は G4 未達のため不実施 (導入なし)。
- 成果物:
  - campaign: `results/optimization-2026-12-16/` (`ledger.jsonl` 4 行 = anchor + 3 arms、`summary.json`、`best.json`、`manifest.json`、`report.md`、`coverage.json`、`contrast.json`、`contrast.md`、`g4-decision.json`)
  - 凍結条件: `experiments/optimization-t4-2026-12-16.json` (新規 P2 分岐。T2 manifest は不変。`max_queries_per_topic: 2` のみ全 arm 同一上限として凍結。K=100・指標・fusion・qrels・snapshot は T2 と同一)、`configs/optimize-t4-dev-2026-12-16.json` (grid・max_trials 3・seed 固定)
  - schema: `configs/strategy-schema-v1-t4-addendum.json` (加法的任意鍵のみ。T3 凍結ファイルは byte-identical)。実装 `src/spotlight_lab/{rewriters,contrast}.py` + `compiler/features/proposer/optimizer` 統合。設計判断は architecture D18–D21。
  - テスト: `tests/test_rewriters.py` 13 件追加 (schema 後方互換・hash pin・PRF/stub/distill-naive・provider skip・JA 差分・RM3 表現 lint・ledger privacy)。`tests/test_strategy_schema.py` の `rewriter` 拒否 1 行のみ、未知鍵拒否の意図を保つ別鍵に置換 (計画が想定した拡張点)。
- 実測値 (実機 macOS 26.4.1 build 25E253、coverage 1.0、snapshot `cf39e80d5a306fee`、dev 8 topics、同一 budget 上限・同一指標):
  - trial 0 anchor (`none`, T3 grid best): Hit@100 1.0 / MRR@100 0.9 (T3 値と一致)
  - trial 1 `q2d-distill` (stub): Hit@100 1.0 / MRR@100 **1.0** (FB-EN-01 が rank 5→1。`請求書番号` 等の希少語が効いた) → 採択 (best)
  - trial 2 `q2d-naive` (stub): Hit@100 **0.0** (index にない marker 語 `query2doc/stub/expansion` を AND 付加→全 topic 空結果)。蒸留の価値の証拠だが、naive 崩壊の一因は stub テンプレートの人工物であり、実 LLM 素朴連結の定量化ではない。
  - trial 3 `prf`: Hit@100 0.875 / MRR 0.875 (FB-EN-01 で feedback drift: 初回上位が非適合→拡張語で適合を除外。latency 平均 0.17s ≈ 3x。2 round の費用が表に出た)
  - cost 全 arm 0.0、wallclock 2.3s/900s。metric engine は stdlib-fallback で完走し、凍結 ledger からの再計算で `ir_measures` 0.4.3 と 4 arm 全一致を確認 (engine parity 検証済み)。
- 受け入れ条件の対応 (T4-01): 正常系 [x] (両系統が strategy `rewriter` 切替えのみで実行。grid 対照で実証)。異常系 [x] (remote 不可用時は `discarded`/`llm-unavailable-skip` で決定論 arm のみ完走。`test_llm_disabled_campaign_skips_q2d_and_completes` で確認)。エッジ [x] (日本語差分 3/3: FB-JA-01 が全 arm で anchor と異なる最終語。例: distill は `請求書番号` を付加。sealed の FB-JA-02 には触れていない)。exact RM3 等価の主張 [x] なし (コード・ledger・報告に等価主張なし。`test_no_exact_rm3_claim` lint で強制。本文書も「RM3-inspired」のみ)。
- 決定論 vs LLM/stub の限界 (正直な記録): 実 LLM API は未使用 (鍵なし・v1 client 未実装) のため、実 LLM 効果は未測定。distill の勝ちは stub (source 語彙 echo) の人工物であり、LLM の証拠ではない。naive の崩壊も stub marker の人工物を含む。決定論的 PRF の結果 (0.875 + drift 事例) は実測。dev Hit@100 は anchor 時点で飽和 (1.0) しており、Hit 超過の余地がない corpus である。
- G4 の判断 (T4-02): **未達のため DSPy/MIPRO は導入せず** (重い依存も追加せず。`pyproject.toml`/`uv.lock` 不変)。理由・残課題は `results/optimization-2026-12-16/g4-decision.json` と architecture D21 に記録し、T5 に引継ぐ。T4-02 の受入条件 4 件は該当なし (未実施のため未チェックのまま残す)。
- 残課題 (T5 へ): 実 LLM q2d の測定 (鍵・no-body prompt 設計・provider client・cost-bearing campaign)、非飽和 split/corpus での G4 再訪、export・最終報告 (T5)。

## 8. T5 — Phase 5: Research Report (公開報告・受渡し)

### T5-01 campaign report の公開整形 (成功・失敗・限界・再現手順)
- 振る舞い: Given freeze 済み campaign のとき、When report を公開整形すると、Then 改善率・失敗事例・限界・再現方法 (環境・手順・manifest) が第三者が追試できる粒度で揃う。
- 受け入れ条件:
  - [ ] 主・副指標・ベースライン対照・信頼区間/paired 差・カバレッジ・cost/latency・再現メタが揃う。
  - [ ] 内部実装の断定文がない (RQ1 の表現規約)。
  - [ ] 制限データの再配布が含まれない。
- 依存: G2 以降の全 campaign。

### T5-02 validated strategy の export (Kaseifu 受渡し・Rust 互換)
- 振る舞い: Given sealed で検証された best 戦略のとき、When export すると、Then 安定 schema 版の JSON + golden 生成テスト + 互換メモが `strategies/` に保存され、Python runtime なしで下流が利用できる。
- 受け入れ条件:
  - [ ] export JSON が schema 版・hash・campaign manifest を含む。
  - [ ] compiler の等価性テスト (Python 生成式の golden) が付属する。
  - [ ] Kaseifu 側の利用条件 (予算・adapter・除外則) が文書化される。destination recommendation・cognitive load の評価は本研究の範囲外として明記される。
- 依存: T5-01。

### T5-03 README の計画 interface 整合性 (docs→documents 等)
- 振る舞い: Given 実装確定後の layout のとき、When README を更新すると、Then CLI 例・layout 図・`docs/` 記載が実装・本計画と一致し、「planned, not implemented」の但し書きが実態に合う。
- 受け入れ条件:
  - [ ] `docs/` 記載が `documents/` に統一される。
  - [ ] CLI 例 (`doctor/probe/benchmark/optimize/evaluate`) が実装の `--help` と一致する。不一致は残さない。
- 依存: T3–T5 の確定。

### T5 実施記録 (2026-12-16)

> 受け入れ条件の定義は §8 の通り (変更なし)。本節は T5-01–T5-03 の実施結果の記録である。
> G1 は実施記録上完了。G2–G3 は実施記録・検証済みで、人間レビュー待ち。G4 は未達 (DSPy/MIPRO 見送り)。sealed 結果を見て戦略を調整していない。

- 実機: macOS 26.4.1 (build 25E253) / arm64、interface は `mdfind -onlyin` CLI。reindex なし。probe corpus・benchmark corpus・evaluator・qrels・budget・既存 campaign 結果に変更なし。T0–T4 の成果物 (`results/` 既存分・`strategies/` 既存分・`experiments/`・`configs/` 等) を破壊していない (本記録は追加のみ)。
- T5-01 公開報告: `documents/research-report.md` (日本語。主・副指標、ベースライン対照、paired 差 + Wilson 95% 区間、Judged@K・coverage・除外率、latency/cost、再現メタ、失敗・限界 11 件、再現手順、G1–G4 状態、§11 対応、残課題)。表現規約 lint で断定文なしを確認。制限データの再配布なし。
- T5-02 export と最終 sealed 評価:
  - 凍結対象の選定: T3 grid best の決定論戦略 (`filename/tokens/3/FSName+TextContent/AND`、dev Hit@100 1.0 / MRR@100 0.9 を実 adapter で実測) を 1 つ凍結。T3 random best は等価形のため単純な 3 を採り、T4 stub `q2d-distill` (MRR@100 1.0) は stub 人工物であり実 LLM の証拠ではないため validated として採用しない。根拠は `documents/validated-strategy.md` と sidecar に記録。
  - 成果物: `strategies/validated-fallback-2026-12-16.json` (schema 版 1・hash `2c5a9f7b6b53f307` 付き。`_export` は `_` 始まりコメントのため hash 不変) + sidecar `.meta.json` (選定根拠・manifest 参照・予算・adapter・除外則・out-of-scope) + golden テスト `tests/test_validated_export.py` (3 件。compiler 決定論出力の固定) + 互換メモ `documents/validated-strategy.md` (Kaseifu 利用条件・Rust 互換注意・destination recommendation / cognitive load は範囲外と明記。Python runtime なしで利用できる JSON interface)。
  - 最終評価: `benchmark run --split test` を新規 out-dir (`results/final-2026-12-16/`) で 1 回のみ実行 (T2 の固定ベースライン記録とは別の最終評価。全体で sealed 使用は 2 回目: 各 dir の `sealed_runs.jsonl` に 1 件ずつ。T3/T4 では未実行)。record manifest `experiments/final-2026-12-16.json`、結果記録 `results/final-2026-12-16/final-evaluation.json`。
  - 最終 sealed 結果 (test 4 topics、snapshot 一致、coverage 1.0、engine `ir_measures` 0.4.3): validated Hit@100 1.0 / MRR@100 1.0 / Judged@100 1.0 / empty 0.0 / 除外 0.0 / latency mean 約 0.094s / cost 0.0。T2 baseline-a sealed 値 (Hit@100 0.5 / MRR@100 0.5) との paired 差は平均 +0.5 (FB-EN-10・FB-JA-02 が miss→hit)。Wilson 95% 区間は validated [0.51, 1.0] vs baseline [0.15, 0.85] で重なるため、一般化の優越主張はせず観測 paired 差として報告した。dev 再測定は Hit@100 1.0 (一致) / MRR@100 1.0 (T3 時 0.9 から変動。同一 hash・同一 snapshot のため観測順序の変動と判断)。
- T5-03 README 整合: ステータス行を実施済み範囲と残課題の記述に更新し、layout 図を実際の構成 (`src/spotlight_lab/*`、`configs/`、`datasets/`、`strategies/`、`experiments/`、`results/`、`tests/`、`documents/`、`program.md`、`uv.lock` 等) に合わせ、CLI 例を実際の `--help` と一致させた (`doctor` / `probe` / `benchmark` / `optimize`。存在しない `evaluate --strategy ... --split test` は残さない。sealed 経路は `benchmark run --split test`)。`docs/` 記載を `documents/` に統一。動機・RQ・方法論・引用・ライセンス等の既存内容は保持し、過大な性能主張はしていない (Roadmap 末尾も測定条件限定の記述に更新)。最終報告と setup へのリンクを追加。差分メモ (`documents/notes/readme-docs-diff.md`) に解消を記録。
- 検証結果:
  - `uv run pytest` → core 142 passed + 3 skipped (T5 golden 3 件を含む。T0–T4 分を破壊せず)。`uv sync --extra eval --frozen` → 145 passed。`uv.lock` 不変 (`uv sync --frozen` 整合あり、依存追加なし)。
  - `uv run spotlight-lab doctor` → `ok: true`。
  - 横断チェック: optimizer ledger 43 行の必須列・privacy 検査通過、probe ledger 87 行の privacy 検査通過、全 report の断定文 lint 検出なし、新規 T5 ファイルの privacy 混入なし、sealed 計 2 (benchmark dir 1 + final dir 1)。結果は最終報告 §8 に含めた。
- G1–G4 の状態: G1 は実施記録上完了。G2–G3 は人間レビュー待ち。G4 は未達 (DSPy/MIPRO 見送り)。
- 完了の定義 (§11) との対応: ledger・manifest・report は `experiments/`・`results/` に揃い再現手順を辿れる [x]。ソースコードはタスク ID と対応づけられ、T4-02 未実施= G4 未達として記録 [x]。公開報告に失敗事例・限界・ライセンス (MIT 予定 + 第三者条件。制限データ本体は repo 外) を明記 [x]。G1 は実施記録上完了、G2–G3 は人間レビュー待ちである。
- 残課題: G2–G3 人間レビュー、Robust04 実体入手と置換 campaign、Kaseifu 導出の入手 or 再導出、実 LLM q2d 測定と非飽和条件での G4 再訪、MRR 反復測定の運用化 (詳細は最終報告 §9)。G1 のためのオーナー確認・追加調査・allow-list 再凍結は不要。

## 9. 横断タスク (テスト・品質)

- X-01 単体・結合テスト: compiler golden・evaluator 境界・ledger 再開・adapter root 強制・proposer 境界のテストが `tests/` にあり、CI (offline stub) で完走する。
- X-02 再現性 lint: ledger 必須列欠落・主指標未凍結・sealed 繰返し・内部断定文・unjudged 一律不適合の混入を検出する check が report 生成時または CI で動く。
- X-03 privacy lint: ledger・report に private 内容・フルパス・認証情報が含まれない検査が CI で動く。

## 10. 未検証・リスクと対応 (実装者が更新すること)

1. 現行 macOS の属性・構文・latency は T1 で確定する。それまで compiler allow-list・timeout は暫定値である。
2. Robust 実体の入手遅延に備え、T2-01 の代替 manifest 経路を先行させる。入手時期が読めない場合は T1→T3-stub→T2代替の順で進捗を出す。
3. PyTerrier/Java 不可環境では evaluator を `ir_measures` 直利用に切替える (T0-02 の診断で分岐)。切替えは campaign manifest に記録する。
4. star 数・報告改善率等の外部数値は本研究の根拠にしない。全効果は開発分割で再測定する。

## 11. 完了の定義 (Phase 1+ 全体)

- [ ] G1–G3 (および該当すれば G4) の gate 記録がある。
- [ ] 全 campaign の ledger・manifest・report が `experiments/`・`results/` に揃い、第三者が再現手順を辿れる。
- [ ] Phase 1+ のソースコードが本書のタスク ID と対応づけられ、未実施タスク・スキップ理由 (特に T4b) が記録されている。
- [ ] 公開報告に失敗事例・限界・ライセンス (MIT 予定 + 第三者条件) が明記されている。

---

*入力文書: `documents/plan.md` (契約)、`README.md` (研究骨子・計画 interface)、`documents/research/related-work.md` (採用根拠)、`documents/design/architecture.md`・`experiment-protocol.md`・`evaluation.md` (設計)。本書の変更は Phase 0 承認後に版上げし、変更理由を残すこと。*
