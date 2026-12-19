# アーキテクチャ設計 (Architecture)

> Phase 0 成果物。`documents/plan.md` §4–§7 および `README.md` §4–§6 に対する設計回答。
> 検証日: 2026-12-15。事実と提案を分離し、各決定に採用理由・代替案・トレードオフを記録する (§9 要件)。

## 0. 設計の要点 (決定事項の要約)

1. Python-first の研究ハーネスとし、Kaseifu (Rust 想定の下流) とは JSON 戦略で疎結合する。
2. `adapter / featurizer / compiler / evaluator / optimizer / proposer` を分離し、AI が変えてよい面と変えてはならない面を物理的に分ける。
3. 戦略は構造化 JSON + schema 検証 + query compiler 経由のみで Spotlight に届く。ソース書き換えなしに実験変数を変える。
4. LLM プロバイダ抽象化を設け、既定はローカル/無課金経路で再現可能にする。
5. 試行 ledger を永続化し、中断再開・重複抑止 (strategy hash) を保証する。
6. 評価器・正解データは AI の書換範囲外。予算 (試行/時間/API 費) は凍結 config で強制する。
7. 研究コーパスは隔離ボリュームに限定し、read-only 検索のみ。自動 reindex・範囲外書換を禁止する。
8. 成果物の置き場は plan.md の `documents/` を正とし、README の `docs/` 記載は追従修正対象として記録する。
9. Python 環境は uv + プロジェクト直下 `.venv` (3.12 固定) とし、再現は `pyproject.toml` + `uv.lock` で担保する。core は標準ライブラリのみ (D10)。

## 1. 全体像

```mermaid
flowchart TD
    D[Versioned corpus and development labels] --> E[Fixed evaluator]
    H[Research agent] --> S[Candidate strategy JSON]
    S --> V[Schema validator and query compiler]
    V --> M[Spotlight adapter]
    M --> E
    E --> L[Trial ledger and diagnostics]
    L --> H
    L --> B[Accepted strategy]
    B --> T[Sealed test evaluation]
    B --> K[Downstream consumers including Kaseifu]
```

上図は `README.md` §4 の図を Phase 0 の正とする。以降の記述はこの図の各箱の責務・境界・入出力を定義する。

### 1.1 Probe と Optimizer の二面構成

- **Probe**: Spotlight の観測特性を明らかにする統制実験系。合成 fixture 中心、少量・解釈可能な実験。Phase 1A。
- **Optimizer**: 固定目的・固定予算の下で strategy 空間を探索する最適化系。Phase 1B 以降。
- 両者は evaluator・ledger・adapter を共有するが、proposer の要否が異なる。Probe は人間が読む診断が主成果、Optimizer は採否判定つきの ledger 蓄積が主成果。
- 決定 D1: 二面を分け、Optimizer が Probe の知見 (属性可用性・演算子意味) を search space 定義に継承する。
  - 採用理由: RQ1 (挙動特性) と RQ2/RQ3 (戦略探索の優劣) の問いの粒度が異なり、同一 loop に混ぜると失敗要因の切り分けができない。
  - 代替案: 単一 loop に統合。却下理由: probe の失敗 (索引未完等) が optimizer の採否に混入し、原因帰属が崩れる。
  - トレードオフ: 共通部品の保守が二重管理になり得る。`spotlight.py`・`evaluator.py`・ledger 形式の共有で抑制する。

## 2. モジュール構成

計画する Python パッケージ (実装は Phase 1 以降。ここでは責務定義のみ):

```text
src/spotlight_lab/
├── probe.py       # 統制実験の定義・実行 (Phase 1A)
├── spotlight.py   # read-only 検索 adapter (mdfind/-onlyin 中心)
├── compiler.py    # strategy JSON → Spotlight クエリ式
├── features.py    # ファイル名・本文・メタデータの特徴抽出
├── evaluator.py   # 固定指標・制約・採否判定 (決定論)
├── optimizer.py   # 試行編成・baseline optimizer (random/grid)
└── proposer.py    # LLM 提案器 (任意・差替可能)
```

上記ファイル名は `README.md` §8 の提案 layout を継承する。`documents/` 配置 (後述 D9) を除き、layout 自体は Phase 0 で変更しない。

### 2.1 Spotlight adapter (`spotlight.py`)

- 責務: 構造化クエリを受けて Spotlight に read-only 検索を発行し、正規化された候補集合 (doc_id 列 + 観測順序 + latency + coverage 参照) を返す。
- 既定 interface: `mdfind -onlyin <corpus_root> '<query>'` + `mdls` による属性確認。Phase 1A で実機検証するまで CLI 順序を ranking とみなさない。
- 任意 interface: 公開 metadata query API を用いる adapter 実装。どちらを使ったかを trial ごとに記録する (README §5 要件)。
- 禁止: reindex 誘発操作、research volume 外への書込み、private 領域の探索。adapter は許可 root 外のパスを受け付けたら実行前に拒否する。
- 決定 D2: adapter を read-only 薄層に限定し、順位・スコアの解釈を持たせない。
  - 採用理由: plan.md §3 の「内部実装を断定しない」要請と、CLI 順序≠Finder 順序の不確かさ (README §5) に対応するため。順序は観測事実として保存し、fusion 則は campaign config で固定する。
  - 代替案: adapter 内でスコア推定・再順位付けを行う。却下理由: 観測モデルと内部モデルの混同を招き、RQ1 の妥当性を損なう。
  - トレードオフ: 順序情報を捨てるわけではなく、MRR 等の計算では観測順序を用いる。ただし「Spotlight の ranking が改善した」という表現は使わず、「観測順序に基づく MRR が改善した」と表現する規約を設ける。

### 2.2 Featurizer (`features.py`)

- 責務: 入力文書から検索語候補を抽出する決定論的部品。`tokens` (分かち書き/tokenize)、`tfidf` (学習コーパス統計)、固有表現、メタデータ抽出、AI 意味特徴 (Phase 2 以降の任意) を提供する。
- plan.md §5 の「特徴抽出」変数に対応。strategy の `source` × `extractor` × `max_terms` で切替え、コード書換なし。
- 日本語対応: 英語 TREC とは別に多言語 fixture を設ける (RQ4)。tokenizer の言語依存は strategy ではなく campaign config の固定条件として記録する。Phase 1 では日本語の最小 fixture (ファイル名・本文の既知語) で adapter 素通しを確認する。
- 決定 D3: 特徴抽出を LLM 呼び出しと分離し、決定論的抽出を既定にする。
  - 採用理由: RQ3 の対照 (固定・非 LLM ベースライン) に勝つか否かを測るには、LLM なしで動く最強の決定論的経路が必要。
  - 代替案: 初日から LLM 抽出のみ。却下理由: API 費・再現性・言語依存の検証なくコストが膨らむ。
  - トレードオフ: 決定論的抽出の実装・保守が増えるが、`scikit-learn` 流の既存 TF-IDF 計算で足り、独自 ML 実装は持たない。

### 2.3 Strategy schema と Query compiler (`compiler.py`)

- 戦略例 (README §6 の仮説例 A/A′ を正とする。検証済み改善ではない):

```json
{
  "source": ["filename"],
  "extractor": "tokens",
  "max_terms": 3,
  "fields": ["kMDItemFSName"],
  "operator": "OR",
  "max_queries": 1
}
```

- schema は `configs/` に凍結版として保存し、campaign ごとに版を固定する。`operator` は `OR/AND` の最小から始め、grouped 式は Phase 1A の probe 結果を受けて拡張する。`fields` は allow-list 制 (検証済み属性のみ)。`max_terms`・`max_queries`・候補取得件数は予算と連動する。
- compiler の責務: escaping・修飾子 (`[c]`/`[d]`)・wildcard (`*`/`?`)・`&&`/`||`・括弧の正規生成。Apple 構文文書 (2011 archive、2026-12-15 確認) を allow-list の根拠とし、文書外の構文は生成しない。agent は shell を直接叩けず、compiler 出力のみが adapter に渡る (injection 防止)。
- 決定 D4: 戦略をコードではなくデータ (JSON) として versioning する。
  - 採用理由: plan.md §5「実験ごとにソース全体を書き換えない」要請の直接回答。差分 review・hash・ledger 蓄積が可能になる。
  - 代替案: 戦略ごとに Python 関数を書く。却下理由: 提案空間の列挙・重複抑止・将来の Rust 移植が困難になる。
  - トレードオフ: 表現力が schema に縛られる。将来の拡張 (入れ子 boolean、複数クエリ fusion 則) は schema 版上げで対応し、旧版戦略の再実行可能性を保つ。

### 2.4 Evaluator (`evaluator.py`)

- 責務: 候補集合と frozen qrels/labels から指標を計算し、制約 (候補・クエリ・latency・cost 予算) と採否を決定論的に返す。AI は evaluator を変更できない (program.md の `prepare.py` 不変制約に対応)。
- 指標計算は `ir_measures` への委譲を既定とし、自作計算を持たない (関連研究の再利用方針)。Hit@K 等の定義は `documents/design/evaluation.md` に固定する。
- 入力文書自体の除外、unjudged の扱い、順序固定則は campaign config で凍結する。詳細は experiment-protocol / evaluation。
- 決定 D5: 評価・採否を決定論プログラムに閉じ、proposer (LLM) は仮説生成・分析専任とする。
  - 採用理由: plan.md §4「AI は仮説生成と分析、評価・採否は決定論」の要請。autoresearch の不変評価の先例とも一致。
  - 代替案: LLM に採否も任せる。却下理由: 自己採点バイアス・再現不能・監査不能になる。
  - トレードオフ: 採否則の設計責任が人間側に残る。主指標・tie-break・制約は campaign 開始前に凍結し、途中変更は新規 campaign として分岐させる運用で cover する。

### 2.5 Optimizer (`optimizer.py`) と trial ledger

- 責務: 試行編成 (提案→検証→実行→記録→採否→予算検査) の loop 本体。README §6 の擬似コードを正とする。初版から deterministic な random/grid 探索を同梱し、LLM proposer の価値を測る対照にする。
- ledger 1 行の必須項目: strategy hash・親試行・仮説文・データセット版+split hash・OS build・index coverage・query adapter・生成クエリ・出力参照 (privacy-safe)・指標・latency・model/version・prompt hash・token/cost・判定・失敗理由。README §9 の列挙を最小要件とする。
- 永続化: 追記専用 ledger (JSONL) + campaign manifest。重複抑止は strategy 正規形 hash で `already_tested` を判定する。クラッシュ・タイムアウトも `crash/discard` として記録し、revert する (autoresearch の運用を継承)。
- 上限: `max_trials`・wall-clock・API 費上限を config で必須化し、optimizer が毎試行検査する。上限到達で freeze し、sealed test は別コマンドでのみ実行する。
- 決定 D6: ledger をファイル追記 + hash 中心にし、DB 導入を見送る。
  - 採用理由: v1 の規模 (数百〜数千試行) では SQLite/DB は過剰。git 管理・人間可読・Rust 下流への受渡しが容易。
  - 代替案: SQLite/DuckDB 中心。将来の拡張余地として残すが、v1 では不採用。
  - トレードオフ: 並列実行時の追記競合・集計速度に上限がある。並列が必要になったら campaign 単位で shard する運用で回避する。

### 2.6 Proposer (`proposer.py`) と LLM プロバイダ抽象化

- 責務: (best strategy, ledger 要約, 許容 search space) → 構造化 mutation 提案 (新 strategy JSON + 仮説文)。開発診断のみを入力とし、sealed labels には触れない。
- プロバイダ抽象化: `proposer.py` 背後に `LLMProvider` interface を置き、(a) ローカル model、(b) remote API (OpenAI 互換等)、(c) offline stub (決定論的・無課金 CI 用) を差替可能にする。model/version・prompt hash・token/cost を ledger に必須記録する。
- 既定方針: 再現性・cost のため、Phase 1 の既定は LLM なし (random/grid) または stub。LLM 有効化は campaign config で明示 opt-in とする。remote 既定で private ファイル内容・フルパス・認証情報を送らない (README §9)。診断は bounded (件数・文字数上限) で渡す。
- 決定 D7: LLM を必須依存にせず、抽象の背後に隠す。
  - 採用理由: RQ3 の対照実験 (LLM あり/なし) を同一 loop で回すため。API 鍵なし環境・CI でも deterministic 部分が動く。
  - 代替案: 特定 vendor SDK 直結。却下理由: vendor lock-in・cost 追跡の分散・将来の MIPRO 接続の困難化。
  - トレードオフ: 抽象層の保守が増えるが、HTTP 薄層 + stub の最小形に留め、LangChain 等の重枠組みは持ち込まない。

## 3. データ・設定の配置

```text
spotlight-lab/
├── README.md
├── program.md               # agent 研究規則・停止条件 (autoresearch program.md 相当)
├── pyproject.toml           # 依存定義 (core は標準 lib のみ) + [project.scripts] spotlight-lab
├── .python-version          # 3.12 固定 (uv が解釈。詳細は D10)
├── uv.lock                  # 再現の正 (コミット対象。詳細は D10)
├── .gitignore               # .venv/ 等を除外
├── configs/                 # 凍結 campaign config + strategy schema
├── src/spotlight_lab/       # 上記 7 モジュール + cli.py/doctor.py (T0 基盤)
├── datasets/                # 準備スクリプト・manifest・合成 fixture (制限データ本体は置かない)
├── strategies/              # versioned 採否済み戦略
├── experiments/             # probe 定義・campaign manifest
├── results/                 # 試行 ledger・診断・報告
├── tests/                   # 単体・結合テスト (offline 中心)
└── documents/               # 本書を含む設計・研究・計画文書 (plan.md の正) + setup.md
```

- `.venv/` (プロジェクト直下の uv 仮想環境) は存在するが追跡対象外 (`.gitignore`)。`uv run` 経由で実行し、グローバル環境は汚さない。

- 決定 D8 (配置): 上記 layout を v1 の正とする。README §8 の `docs/` 記載は `documents/` に読み替える。
  - 採用理由: plan.md §9 の成果物パス (`documents/...`) が Phase 0 の契約であり、README 自身が "planned interfaces, not implemented features" と断っている。plan.md を正とし、差分を本書に記録する (本節) ことで §9 の「README と plan.md の差分を記録」要件を満たす。
  - 代替案: `docs/` 新設。却下理由: 二重管理・リンク切れ・Phase 0 契約違反になる。
  - トレードオフ: README §8 の修正が別途必要 (implementation-plan のタスクに計上)。

## 4. 将来の Rust 相互運用

- 決定 D9: 戦略の安定 JSON schema + ファイル interface を Rust 側との境界とし、Python runtime 依存を持ち込ませない。
  - 採用理由: plan.md §7「将来 Rust から利用」要請。validated strategy は値オブジェクトとして export できれば足り、推論 runtime の移植は不要。
  - 代替案: (a) Python ライブラリ化して FFI、(b) 初日から Rust 実装。いずれも Phase 1 の研究速度を損なう。
  - トレードオフ: compiler の二重実装 (Python/将来 Rust) で等価性検証が必要になる。schema 版 + 適合テスト (golden query 生成テスト) を境界契約として残す。

## 5. 非機能要件の割付け

| 要求 (plan.md §7) | 割付け先 |
|---|---|
| Python-first | `src/spotlight_lab` 全体。科学計算は既存 lib に委譲し独自 ML 実装なし |
| 疎結合 | adapter/featurizer/compiler/evaluator/optimizer/proposer の分離 + JSON 境界 |
| LLM 抽象化 | `proposer.py` 背後の provider interface + stub |
| 永続・再開 | JSONL ledger + manifest。optimizer が先頭から再開可能 |
| 重複抑止 | strategy 正規形 hash。`already_tested` で skip |
| 評価・正解の保護 | evaluator と labels を agent write-scope 外に。ファイル権限・運用 (別コマンド) でも担保 |
| 隔離コーパス | 専用 volume のみ。adapter が root 外拒否。reindex 禁止 |
| Rust 相互運用 | 安定 schema + JSON export。詳細は D9 |
| Python 環境・再現性 | uv + `.venv` + `uv.lock`。core は標準 lib のみ、dev/eval を層分け。詳細は D10 |

## 6. 検証できていない前提・リスク

1. 現行 macOS の属性・構文の実効性は Phase 1A で検証する。それまで compiler の allow-list は archive 文書ベースの暫定とする。
2. mdfind の latency・候補上限・順序安定性は未測定。optimizer の既定 timeout・retry 方針は Phase 1A の計測後に確定する。
3. PyTerrier/Java の導入可否は未検証。evaluator は `ir_measures` 直利用でも動く二段構えにする (implementation-plan に doctor タスク)。
4. 日本語 tokenizer・形態素処理の選定は未決定。Phase 1 では最小 fixture で素通し確認に留め、選定は Phase 2 以降の fixture 結果を条件とする。
5. Python 3.12 系以外 (例: Homebrew 3.15 系) での動作は T0 の検証対象外。doctor は `requires-python >=3.12` を要件とし、3.12 系での再現は `uv sync --frozen` で担保する。

## 7. Python 環境・パッケージ管理

- 決定 D10: 環境管理は `uv` + プロジェクト直下 `.venv`、Python は `.python-version` で 3.12 に固定し、再現は `pyproject.toml` + `uv.lock` で担保する。
  - 採用理由: (a) `uv sync --frozen` 一発で追試環境を再現でき、Phase 0 の再現性要請 (plan.md §7) に直接応える。(b) `.venv/` をプロジェクト直下に閉じ込め、グローバル環境を汚さない。(c) lockfile をコミット対象にすることで依存解決の揺れを排除し、CI・第三者再現の手順が単純になる。(d) Python-first の研究ハーネス方針 (§0-1) と整合し、科学計算エコシステムを利用可能にする。
  - 代替案: (a) Homebrew グローバル pip。却下理由: グローバル汚染・版衝突・再現不能で、研究の追試可能性を損なう。(b) pyenv + venv。却下理由: 構成自体は可能だが、解決・lock・sync が一体の uv に比べ手順が多く、lock 標準化の利点がない。(c) conda / poetry。却下理由: conda はチャネル・容量の重さ、poetry は速度・lock 運用の点で本規模には過剰。いずれも T0 の「標準 lib のみ」方針と相性が悪い。
  - トレードオフ: uv 自体の導入が前提になる (手順は `documents/setup.md`)。`uv.lock` の更新時は差分レビューが必要 (意図しない版上げの混入防止)。
- Python 版の方針: `.python-version` は `3.12`、`pyproject.toml` は `requires-python = ">=3.12"`。Homebrew の 3.15 系は使わない (T0 時点の検証は uv 管理の 3.12 系で行う。§6-5)。
- 依存の層分け (core に重い依存を持ち込ませない):
  - core: T0 では標準ライブラリのみ (追加依存ゼロ)。`doctor`・将来の probe/evaluator の決定論部品はこの層に置く。
  - dev: pytest 等のテスト用。uv 標準に従い `[dependency-groups] dev` で定義し、通常の `uv sync` で入る。
  - eval: Phase 2 で使う `ir-measures` (related-work §5 の採用判断) 等を optional extra (`[project.optional-dependencies] eval`) として定義し、`uv sync --extra eval` でのみ入る。T0/T1・CI の既定経路は dependency-free のままにする。
  - `llm` / `dspy`: Phase 3 以降の opt-in として予約するが、現時点では extra として定義しない。理由: Phase 3 (T4b) が条件付きであり、未確定の重い依存を `uv.lock` に持ち込む必要がないため。導入時に版・optuna 有無を manifest に記録する (T4-02)。
- `.venv` 運用: `.venv/` は `.gitignore` で追跡対象外。実行は `uv run` 経由 (`uv run spotlight-lab doctor`、`uv run pytest`) とし、直接の system python 呼び出しやグローバル pip install をしない。エントリポイントは `[project.scripts]` の `spotlight-lab` (`src/spotlight_lab/cli.py:main`)。
- PyTerrier / Java は必須依存にせず、`spotlight-lab doctor` で有無を診断する (related-work §5 の「Java 必須にしない」判断を継承)。evaluator の `ir_measures` 直利用への切替えは campaign manifest に記録する (implementation-plan §10-3)。
- 決定 D11 (T2, 2026-12-16): BM25/TF-IDF 参照系は stdlib 実装 (`reference.py`) とし、scikit-learn を eval extra に追加しない。採用理由: Java 不可で Terrier 経路が動かず、56 文書規模に重いバイナリ依存は不要で、式の監査容易性を優先した。代替案 (scikit-learn 追加) は Robust 置換 campaign で corpus 規模が増えた場合に再検討する。

## 8. T3 決定 (2026-12-16, Phase 3: Autonomous Research Loop)

- 決定 D12 (strategy schema v1 正式化): 必須 7 鍵 (`schema_version/source/extractor/max_terms/fields/operator/max_queries`) + 任意 2 鍵 (`match` 既定 `substring`、`modifiers` 既定 `cd`) とし、`_` 始まりをコメントとして無視、それ以外の未知鍵・未知属性・型/値域外・予算超過・未 escaping を実行前に拒否する (`compiler.validate_strategy` + `check_budgets`。詳細は `configs/strategy-schema-v1.json`)。
  - 採用理由: T1 の golden 出力 (A→A′、既定 `substring`/`cd`) を変えずに検証を厳格化し、旧版 v1 (任意鍵なし) が既定値へ migrate して再実行できる (`migrate_strategy`)。agent が shell を直接叩く経路は作らず、compiler 出力のみ adapter へ渡す。
  - 代替案: (a) 未知鍵を黙って無視。却下理由: typo 戦略の混入・budget 改変の隠れ経路になる。(b) 版上げで旧 hash を破棄。却下理由: 再実行可能性が崩れる。正規形 hash は任意鍵の既定値を含めて安定化する。
  - トレードオフ: 正規形に既定値を含むため T2 以前の非公式 hash と値は変わる。T2 ledger が strategy hash を使っていないため実害なし。
- 決定 D13 (trial ledger): 追記専用 JSONL + `strategy_hash` による `already_tested` 重複抑止 (判定を問わず既出 hash は再実行せず `discarded` 記録) + crash/timeout の `crashed`/`discarded` 記録・revert。必須列は README §9 / program.md §5 の列挙通り。出力参照は corpus 相対 relpath のみ (絶対パス・本文・認証情報は `assert_privacy_safe` が拒否)。DB を見送りファイル追記 + hash 中心を継続 (D6 の継承)。
  - 採用理由: 数十試行規模では git 管理・人間可読・Rust 下流受渡しが容易で、resume が先頭からの追記再開で足りる。
  - 代替案: SQLite 中心。将来の並列 shard 時に再検討。
- 決定 D14 (optimizer 予算): `max_trials` (baseline 後の提案数。総行数 = +1)・`max_wallclock_s`・`max_cost_total` を config 必須化し、毎試行前に検査。上限到達で freeze し best を seal。`--trials` は縮小のみ可 (拡大拒否)。split は dev 固定で、test を渡す config は起動拒否。sealed 実行経路を持たない (別コマンド `benchmark run --split test` のみ)。
  - 採用理由: LLM loop の暴走・課金事故・test-set tuning を構造的に塞ぐ (P6/E4 の実装化)。
  - トレードオフ: 上限が tight だと探索不足になる。`summary.json` に予算消化率を必須記載し次 campaign の根拠にする。
- 決定 D15 (search space): フォールバック凍結空間は 32 通り (`source` 2 × `extractor` 2 × `max_terms` {3,5} × `fields` 2 × `operator` 2 × `max_queries` {1})。`metadata`/`dir` は schema 有効だが当該 corpus に情報がないため空間から除外 (理由を config に記録)。`max_queries` は凍結予算に合わせて 1 に固定。
  - 採用理由: RQ3 の同一空間・同一予算の対照 (random/grid vs stub) を測れる最小の識別空間。`fields` に `TextContent` を含めたのは hard (filename-mismatch) 対策の仮説を検証するため。
- 決定 D16 (term extraction): `features.py` が `source` × `extractor` を決定論的に写像する。`filename` + `tokens` は `benchmark.filename_terms` と byte 一致 (baseline A 保存)。`body` は key・語彙を含む本文順トークン。`tfidf` は同一候補の tf-in-source × idf 並替え。per-file coverage token (`bmcovNNN`) は idf が最大になるため抽出対象外 (自己除外後に空になる罠の除去)。
  - 採用理由: baseline 再現と hard 対策 (body key) の両立。代替案 (corpus 全文の素朴連結) は filler 語の混入で精度が落ちるため不採用。
- 決定 D17 (proposer 抽象): `LLMProvider` 相当の `create_proposer(stub/random/grid/remote)` を置き、既定は無課金・決定論の stub。stub は A→A′ の単一 mutation 順 (body 追加→tfidf→max_terms 5→TextContent 追加) を優先し、尽きたら決定論 fallback 采样する。入力は開発診断の bounded 要約のみ (上位成功/失敗各 k 件・文字数上限。sealed を渡す引数自体がない)。`prompt_hash`・token/cost を毎試行記録。remote は `remote_enabled + SPOTLIGHT_LAB_LLM_API_KEY` の明示 opt-in がなければ stub 相当 (`remote-unavailable`) で完走し、本文・絶対パス・認証情報を prompt に載せない。sealed/evaluator/budget 変更の示唆は `validate_proposal` が拒否する (素朴な `budget` 言及は許容し、`change the budget` 等の変更提案のみ拒否する)。
  - 採用理由: RQ3 の対照を同一 loop で回し、鍵なし CI・無効環境でも完走させる (D7 の継承)。
  - トレードオフ: 抽象層の保守が増えるが HTTP 薄層 + stub の最小形に留める (LangChain 等は持ち込まない)。
---

## 9. T4 決定 (2026-12-16, Phase 4: Optimization)

- 決定 D18 (schema v1 加法的拡張): 必須 7 鍵は不変。任意鍵に `rewriter` (`none/prf/q2d-distill/q2d-naive`、既定 `none`) と `rewriter_params` (rewriter 別に検証・既定充填。`none` には非空禁止) を追加した。T3 凍結ファイル (`configs/strategy-schema-v1.json`) は書換えず、差分のみ `configs/strategy-schema-v1-t4-addendum.json` に記録した。`rewriter: none` は恒等写像のため `strategy_hash` の入力から除外し、拡張前の戦略の hash・golden 出力を byte-identical に保つ (新テストで T3 hash を pin 留め)。非既定 rewriter は hash に含め、挙動の異なる戦略の衝突を防ぐ。
  - 採用理由: T4-01 の受入条件 (両系統が `extractor`/`rewriter` 切替えのみで実行) を満たしつつ、T1–T3 の再実行可能性を崩さない唯一の形。`test_strategy_schema.py` の `rewriter` 拒否行のみ、未知鍵拒否の意図を保つ別鍵に置換した (計画が想定した拡張点)。
  - 代替案: (a) 版上げ v2。却下理由: 旧戦略の再実行・既存 ledger との互換が崩れる。(b) rewriter を strategy 外の campaign 条件にする。却下理由: arm 切替えが config 書換になり「切替えのみで実行」に反する。
- 決定 D19 (rewriter 実行意味・予算会計): `none` は従来の単一 round。`prf` は base 検索→上位 D 件の accessible documents (自己除外) → `Σ_d tf(w,d)·idf(w)` の RM3-inspired スコア (順位重みなし。exact RM3 等価は主張しない。式は `rewriters.py` に固定) → 上位 E 語を base に追加 → final 検索の 2 round。`q2d-distill/naive` は擬似文書→蒸留 (indexable filter + rarity 順位) / 素朴連結 (先頭 E 生トークン) の付加 → 単一検索。最終語数は `base[:max_terms] + expansion[:E]`、per-topic `num_queries` (1 or 2) を evaluator に渡し、生成時間を通話 latency に加算する。T4 campaign は P2 分岐として `max_queries_per_topic: 2` を凍結した (T2 manifest は不変。全 arm 同一上限・同一 K・同一指標)。
  - 採用理由: PRF の feedback round を隠さず latency・query 数として表に出すことが、対照表の正直さの条件。単一 round に収める代替 (in-process 疑似 feedback) は検索器由来でなく PRF と呼べないため不採用。
  - トレードオフ: AND 下での語追加は過剰限定の危険がある (実測で PRF 0.875・naive 0.0)。これは失敗ではなく測定対象であり、contrast 表に記録する。
- 決定 D20 (擬似文書 provider 境界): `create_pseudodoc_provider(stub/remote)` を置き、既定 stub (決定論・無課金・無送信。`query2doc-stub` marker) で経路検証とオフライン対照を行う。remote は `--remote-enabled` + API キーの明示 opt-in のみ。不可用・未実装時は `LLMUnavailableError` を optimizer が `discarded`/`llm-unavailable-skip` に写像し、決定論 arm のみで完走する (テストで確認)。擬似文書テキストは永続化せず、語 + digest のみ ledger に載せる (privacy lint 適合)。
  - 採用理由: D17 (proposer 抽象) の T4 版。鍵なし CI・無効環境でも完走し、実 LLM 効果を「未測定」として正直に残す。
- 決定 D21 (G4 ゲート判定・見送り): T4-01 実測 (dev Hit@100: anchor 1.0 / stub-distill 1.0 (MRR 1.0) / naive 0.0 / prf 0.875。両エンジン一致) を受け、G4 は未達とした。理由: (a) 主指標が T3 決定論 best で既に飽和 (1.0) し、LLM 拡張の Hit 超過の見込みを立てられない。(b) 唯一の勝ち (stub-distill) は source 語彙を echo する stub の人工物で、実 LLM の証拠ではない。実 LLM 効果は未測定。(c) MIPRO (数百評価×LLM 呼出し) の費用対効果が立たない。よって DSPy/MIPRO を導入せず、重い依存も追加しない (`pyproject.toml`/`uv.lock` 不変)。判断記録は `results/optimization-2026-12-16/g4-decision.json`、残課題 (鍵・no-body prompt 設計・client 実装・cost-bearing campaign・非飽和 split での再訪条件) は T5 に引継ぐ。
  - 採用理由: plan の条件付き方針 (T4-02 ゲート G4) の直接実施。時期尚早な導入は過適合と課金事故の元になる。
---

## 10. T5 決定 (2026-12-21, ThinkQE-inspired iterative expansion / issue #9)

- 決定 D22 (schema v1 再加法的拡張): 必須 7 鍵は不変。任意鍵に `query_mode` (`single`/`term-chunks`/`rewriter-branches`、既定 `single`、ただし `thinkqe` のみ省略時 `rewriter-branches`) を追加し、`rewriter` に `thinkqe` を追加。`rewriter_params.thinkqe` は型付き検証 (int range / 厳格 bool / 宣言 choice) で `rounds`/`feedback_docs`/`expansion_terms`/`expansion_count`/`redundancy_filter`/`accumulate`/`keep_base`/`base_branch`/`branch_order`/`fusion`/`reasoning`/`reasoning_provider` を検証・既定充填する。差分は `configs/strategy-schema-v1-t5-addendum.json` に記録し、T3 凍結ファイルと T4 addendum は書換えない。`strategy_hash` は既定 rewriter に加えて既定 `query_mode: single` を除外し、既存戦略の hash・golden 出力を byte-identical に保つ (hash pin テスト維持)。未知 key 拒否は維持。
  - 採用理由: T4-01 (D18) と同じ「加法的 optional + 既定値 strip」パターンで、既存 campaign/frozen config を再実行可能なまま新機能を追加できる。
  - 代替案: schema v2。却下理由: 旧戦略の再実行と既存 ledger の互換が崩れる。
- 決定 D23 (`query_mode` と複数クエリ fusion): `single` は従来どおり 1 query。`term-chunks` は `rewriter=none` 専用・`max_queries >= 2` で bounded term vector を連続 balanced chunk に分割し、各 chunk を compiler 経由で compile して既存 `concat-dedup-first` で fusion する。`rewriter-branches` は `rewriter=thinkqe` 専用で、base branch + 最終ラウンド variant branch を `compile_strategy_branches` (重複 query dedup、`max_queries` 超過は明示エラー) で compile する。未対応組合せと no-op は `CompileError` で明示拒否する (`none`+`rewriter-branches`、`prf`+`term-chunks`、`thinkqe`+`single`+`base_branch=true`、`max_queries < base_branch + expansion_count`)。
  - 採用理由: 「max_queries 1–8 がすべて単一 query に縮退する」現状の未使用機能を、既定挙動を変えずに strategy JSON から到達可能にする。
- 決定 D24 (`thinkqe` 反復実行意味・予算会計・cache state): round ごとに scoped search → 上位 D 件の accessible feedback docs (self 常時除外、`redundancy_filter` 時は `used_docs` も除外) → thinking → expansion → 累積/置換 (総語数は compiler 上限 32 で bound)。最終 branch は `branch_order` で並べ、optimizer は既存 `concat-dedup-first` で fusion する。全実行検索を `num_queries` に数え、`required_search_queries` (`rewriter-branches`: `rounds + expansion_count`、`single`: `rounds + 1`) が `max_queries_per_topic` を超える戦略は `check_budgets` が `budget-exceeded` で拒否する (thinkqe のみに適用し既存 rewriter の挙動は不変)。cache phase/feedback_state には round/used_docs/current_terms/accumulated_terms/branch_index/analysis_digest を含め、同一 query bytes は topic 内 memo で重複検索しない。
  - 採用理由: 予算と検索回数を隠さず表に出す D19 の原則を反復 rewriter に拡張。
- 決定 D25 (reasoning/thinking layer 必須 + provider 境界): 新モジュール `reasoning.py` が二相 (i) thinking (provider が匿名 bounded excerpt + query terms を解析し concepts/ambiguities/alternative_interpretations/missed_facets/proposed_terms を構造化出力) と (ii) expansion (`derive_expansion_terms` が analysis を優先しつつ feedback evidence に grounded な novel term のみ採用) を分離する。既定 `StubReasoningProvider` は決定論・無課金・無送信で `real_reasoning=false` を明示し、真の reasoning の証拠として報告しない。`LocalReasoningProvider` は loopback (`127.0.0.1`/`localhost`/`::1`) の OpenAI-compatible `/chat/completions` に stdlib `urllib` で接続する privacy-safe transport で、非 loopback URL を実行前に拒否し、ID-free bounded request のみ送信、`real_reasoning=true` と token/cost/model provenance を記録する (依存追加なし)。`RemoteReasoningProvider` は `--remote-enabled` + API key の opt-in のみで、v1 は未承認 transport のため常に `LLMUnavailableError` → optimizer は `discarded`/`llm-unavailable-skip` + `reasoning_provenance.measured=false` を記録し未測定として報告する。private corpus 内容・ID・path・raw 結果は送らない。analysis 出力は shared filter token へ sanitize してから compiler/escaping 境界経由でのみ query に変換し、raw model text を補間しない。実 model は `reasoning_provider` 注入で thinking phase を駆動できる。ledger には provider/model/version/prompt_hash/request_digest/analysis_digest/counts/tokens/cost を記録し、privacy-safe 投影では集約 `reasoning_provenance` のみ保持する。
  - 採用理由: issue #9 更新の必須要件 (reasoning layer を optional でなく必須に、privacy-safe な provider 抽象)。依存追加なし・既存 privacy 規則を守る。
- 決定 D26 (synthetic 評価プロトコル): 既存 campaign の指標/Kaseifu 基準に縛られない新規プロトコルとして、6 topics/32 docs の完全 synthetic fixture + in-process 決定的 matcher で Hit@10 (主)・Hit@2・MRR@10 (副) を aggregate-only で報告する (`configs/thinkqe-synthetic-eval-v1.json`, `thinkqe_eval.py`, `results/thinkqe-synthetic-eval-v1/`)。reasoning on/off を含む 8 ablation を同一 fixture/budget (max_queries_per_topic=8) で比較。latency は未測定。実 host corpus/held-out は使用せず、#7/#8 の代替でもない。
  - 採用理由: 既存 fallback dev は Hit@100 飽和で拡張要素の差を識別できないため、各要素を分離できる fixture を別途用意する。
- 決定 D27 (local reasoning transport + focused Robust04 dev evaluation): owner 承認下で、`LocalReasoningProvider` の loopback-only OpenAI-compatible transport と `configs/thinkqe-robust04-dev-v1.json` / `thinkqe_robust04.py` による focused dev 評価を追加した。local provider は非 loopback/credentials 付き/base path なし URL を拒否し、ID-free bounded request のみを送信、`json_schema` 応答制約 (5 keys 必須・各配列 maxItems 4・additionalProperties false)・`max_tokens=512`・bare array fallback・prompt_hash (system prompt + schema)・`analysis_rounds`/`malformed_rounds` provenance を記録する。評価は live inventory/qrels hash/dev-input hash/80 coverage を検証し、score-free deterministic 10-input subset (seed 20261221) で baseline-none / prf / thinkqe-local / thinkqe-local-reasoning-off を aggregate-only で比較した。per-query timeout 60s と per-topic latency gate 300s (5×60s) を分離し、timeout は明示エラーとする。結果: n=10 では thinkqe-local は baseline と同値 (Hit@1 0/10, Candidate Hit@100 2/10, MRR 0.0058)、PRF は 1/10、latency mean は 97.82s vs baseline 12.11s。実 model は 30/30 rounds 有効な structured analysis (`malformed_rounds=0`, tokens 38,331, cost 0) を返したが、この subset で改善は観測されなかった。consumed held-out/既存 campaign/config/結果は不変。
  - 採用理由: issue #9 の残課題だった実 model・privacy-safe transport・host corpus 実行を、既存の凍結済み campaign を触らず小規模 dev-only で検証するため。n=10・単一小型量子化 model・高負荷 host index のため一般化しない。

---

*関連文書: `documents/research/related-work.md` (採用根拠)、`documents/design/experiment-protocol.md` (実験運用)、`documents/design/evaluation.md` (指標・ベースライン)、`documents/plans/implementation-plan.md` (Phase 1 以降のタスク分解)、`documents/plans/thinkqe-iterative-expansion.md` (issue #9 / T5 計画)。*
