# セットアップと doctor 目視手順 (T0-01)

> `spotlight-lab doctor` の目視確認手順。Python 環境方針は `documents/design/architecture.md` D10 を正とする。

## 1. 前提

- macOS (Spotlight の `mdfind` / `mdls` が必要)。
- `uv` が導入済みであること (`uv --version` で確認)。
- Homebrew の `python3` (3.15 系) は使わない。uv 管理の Python 3.12 を使う。

## 2. 環境再現

```bash
uv sync --frozen
```

- `.python-version` (3.12) のもとでプロジェクト直下 `.venv/` が作られる。
- 再現の正は `pyproject.toml` + `uv.lock`。`uv.lock` との不整合があれば `--frozen` が失敗するので、その場合は `uv lock` し直して差分をレビューする。
- `.venv/` は追跡対象外 (`.gitignore`)。グローバル環境は汚さない。
- 評価用 extra (Phase 2, `ir-measures` 等) が必要な場合のみ:

```bash
uv sync --extra eval --frozen
```

## 3. doctor の実行

```bash
uv run spotlight-lab doctor
```

- 正常時は終了コード 0 で版情報が JSON で出力される (OS build・Python 版・`mdfind`/`mdls` 有無・research volume 有無・Java/PyTerrier 有無)。
- research volume を別パスで運用する場合は `--volume` で指定する (既定: `/Volumes/SpotlightLab`):

```bash
uv run spotlight-lab doctor --volume /tmp/fakevol
uv run spotlight-lab doctor --volume /tmp/fakevol --format text
```

## 4. 期待結果 (正常系)

- `"ok": true`、終了コード 0。
- `python.meets_requirement: true` (3.12.x で実行されていること)。
- `cli.mdfind` / `cli.mdls` が `found: true`。
- `volume` が `mounted/is_dir/readable: true`。
- `optional.java` / `optional.pyterrier` は `available` / `unavailable` のいずれでもよい (doctor の成否に影響しない)。

## 5. 異常時の対処

| doctor の issue | 意味 | 対処 |
|---|---|---|
| `volume-not-mounted` | research volume が mount されていない | 隔離 volume を mount して既定パスに配置する。別運用なら `--volume` で指定する。T1 の実験開始には coverage 確認が別途必要。 |
| `volume-not-a-directory` | パスがディレクトリでない | 研究用ディレクトリを用意し直す。 |
| `volume-not-readable` | 読み取り権限がない | `ls -ld <path>` で所有者・権限を確認し、実行ユーザーが読めるようにする。 |
| `cli-missing-mdfind` / `cli-missing-mdls` | Spotlight CLI 不在 | macOS 上で `mdfind` / `mdls` を利用可能にする (Xcode Command Line Tools 等)。非 macOS では研究自体が不可 (`os-unsupported`)。 |
| `python-version` | Python < 3.12 | `.python-version` のもとで `uv sync --frozen` し直す。Homebrew の 3.15 系を直接使わない。 |
| `os-unsupported` | 非 macOS | macOS マシンで実行する。 |

Java に関する注意: `/usr/bin/java` が存在しても runtime 未導入の stub の場合がある (doctor は `status: "unavailable"` と報告する)。Java 不在でも doctor 自体は成功し、PyTerrier 経路のみ「不可/未検出」となる。PyTerrier/Java が必須になるのは Phase 2 (T2) 以降であり、その場合も `ir-measures` 直利用への切替えが可能 (T0-02 の診断で分岐し、campaign manifest に記録する)。

## 6. research volume の準備 (T1)

> 実績日: 2026-12-16。実機 macOS 26.4.1 (build 25E253) / arm64 での再現手順。

### 6.1 構成の正

- 実体: `~/.local/share/spotlight-lab/SpotlightLab.sparseimage` (HFS+、名目 4GB、volume 名 `SpotlightLab`)。
- mount 先: `/Volumes/SpotlightLab`。corpus root: `/Volumes/SpotlightLab/corpus`。
- 索引: `mdutil -i on /Volumes/SpotlightLab` 済み。
- volume には probe 用 fixture (corpus root 配下) 以外を書かない。

### 6.2 再現手順

```bash
# 初回作成 (済み。再作成が必要な場合のみ。HFS+ を指定する。§6.3 参照)
hdiutil create -size 4g -type SPARSE -fs HFS+ -volname SpotlightLab \
  ~/.local/share/spotlight-lab/SpotlightLab.sparseimage

# mount (未 mount の場合。ユーザー承認済みの当該 sparseimage に限る)
hdiutil attach ~/.local/share/spotlight-lab/SpotlightLab.sparseimage

# 索引有効化の確認 (無効なら on にする。reindex 操作はしない)
mdutil -s /Volumes/SpotlightLab
mdutil -i on /Volumes/SpotlightLab

# mount と doctor の確認
ls /Volumes/SpotlightLab
uv run spotlight-lab doctor
```

### 6.3 APFS では索引されなかった記録 (重要)

- APFS 形式の sparsebundle では、新規ファイルが `mdfind -onlyin` に
  ヒットしなかった (索引されなかった)。
- HFS+ 形式の sparseimage では索引された。新規ファイル作成後、数秒〜十数秒で
  `mdfind -onlyin /Volumes/SpotlightLab` の名前・本文クエリにヒットする。
- よって research volume は HFS+ の sparseimage を正とする。
  APFS での再作成・形式変換はしない。
- 参考観測: `mdls -name kMDItemTextContent` は .txt で null を返すが、
  `mdfind` の `kMDItemTextContent == "*...*"cd` 本文クエリはヒットする。
  (`mdls` の null は「本文が索引されていない」ことを意味しない。)

### 6.4 probe 実行手順 (T1)

```bash
# fixture 生成 (seed 固定・決定論的。メンバー表は datasets/ に保存)
uv run spotlight-lab probe make-fixtures

# coverage 確認 (100% 未満では scored 集計に進まない)
uv run spotlight-lab probe coverage

# 全 probe 実行 (表 + ledger を results/ に保存)
uv run spotlight-lab probe run --out-dir results/probe-YYYY-MM-DD --repeats 10
```

- ingestion 待ちの目安: 新規ファイルは数秒〜十数秒でヒットした
  (2026-12-16 の別途試験では約 2–3s、事前確認では 12–15s)。
  coverage poll の既定 (interval 5s / timeout 180s) は保守的なまま据え置く。
- 禁止: `mdutil -E` 等の reindex 操作、volume 外への書込み・探索。

### 6.5 T1-02 Title / Keywords 追試 (2026-12-19)

- 専用 fixture root の basename は `attribute-reprobe-2026-12-16`。
  既存の `corpus` / `benchmark` / sealed は変更せず、`mdutil -s` で indexing
  enabled を確認した。OS は macOS 26.4.1 (build 25E253) / arm64、filesystem
  は HFS+、query adapter は `mdfind -onlyin` CLI。
- RTF info group に固有 Title / Keywords token を書いた fixture と、PDF 1.4
  形式を意図した Info dictionary (`/Title` / `/Keywords`) に別 token を書いた
  fixture を Python 標準ライブラリで生成し、通常の `.txt` body-only control
  も置いた。生成 PDF の stream validity は独立検証していない。
- 新規ファイル後の filename poll (5 秒間隔 / 180 秒 timeout / 35 attempts)
  は 0/3 件のまま収束しなかった。全 fixture の `mdls` で Title / Keywords /
  ContentType / TextContent は `(null)`。各 Title / Keywords query に加え、
  同じ root の filename / body control query も 0 件だった。既存 corpus の
  filename と body の既知 query は結果を返した。
- よって値の Spotlight 上の存在確認ができておらず、Title / Keywords の検索可否は
  **未判定**。新規 root の query miss を属性不対応の根拠にしない。RTF/PDF
  container に値を書いたことは Spotlight が値を抽出した証明ではない。
- 別試行 (親 worktree で直接実行・再実行): volume root 直下に Python 標準ライブラリで RTF
  info group の Title `T1RootRtfTitleK9Q4` / Keywords `T1RootRtfKeywordM7P2`
  / body `T1RootRtfBodyZ3X8` を含む fixture を作成。indexing enabled の状態で、
  5 秒間隔の filename poll は2回目 (約10秒) に hit し、`mdls` は
  `kMDItemContentType=public.rtf`、両属性の既知値、`kMDItemFSName` を返した
  (`kMDItemTextContent` は `(null)`)。Title / Keywords / TextContent / FSName の
  各属性 query は fixture を返した。`mdimport` / reindex なし。
- この陽性観測は**当該 RTF route に限る**。`mdfind -onlyin` は volume root
  scope (専用 subdirectory ではない) であり、検索範囲は前の試行より広い。
  query tokens は固有で、corpus / benchmark / sealed は変更されていない。
  この試行の実行環境は macOS 26.4.1 (build 25E253) / arm64、HFS+。
  サブエージェントの初回報告後に fixture を再生成して同じ属性 query を再実行し、
  結果取得後に fixture を削除した。したがって追報だけでなく、親 worktree で
  直接取得した観測として記録する。ただし1環境・1形式・1 metadata route の結果であり、
  他形式や OS 条件への一般化はしない。
- `mdutil -E`、`mdimport`、再索引を誘発する操作は実施していない。raw 結果・
  manifest・制約・公開資料の URL は
  `results/attribute-reprobe-2026-12-19/` に保存。

## 7. フォールバック benchmark の手順 (T2)

> 実績日: 2026-12-16。当時 TREC Robust04 実体は NIST agreement が必要でこの環境になかったため、決定論的合成の別 campaign (`benchmark-fallback-v1`) で先行した。Robust 置換は別 campaign とし、混ぜない。NIST agreement 取得後、2026-12-20 に §10 の Robust04 D2D campaign を実施した。

### 7.1 評価用 extra の使い方

```bash
# 指標計算の委譲先 ir-measures を入れる場合のみ (通常は不要)
uv sync --extra eval --frozen

# 通常に戻す (既定 env は dependency-free のまま)
uv sync --frozen
```

- `eval` extra の現内容: `ir-measures>=0.4.1` のみ。T2 で scikit-learn 等の追加は見送った (理由: Java 不可のため PyTerrier 経路が動かず、56 文書の参照系に重い依存は不要。stdlib の BM25/TF-IDF (`src/spotlight_lab/reference.py`) で代替し、式・トークナイザを文書化した)。
- テストは core 環境でも通る (委譲の差分テストのみ skip)。実 campaign の計測は eval extra 導入状態で行い、エンジン名・版を結果に記録する。
- core (`src/spotlight_lab/`) に重い依存を入れない方針は維持する。将来の追加は `eval`/`dev` extra に限り、理由と版を記録する。

### 7.2 フォールバック campaign の実行手順

```bash
# Robust04 inventory の読み取り専用検証 (aggregate-only、実体が許可済みの場合)
uv run python datasets/prepare_robust04.py \
  --authorized-root "$ROBUST04_AUTHORIZED_ROOT" \
  --corpus-root "$ROBUST04_CORPUS" \
  --qrels-file "$ROBUST04_QRELS"

# corpus 生成 (benchmark 専用 root。probe の corpus には触れない)
uv run spotlight-lab benchmark make-corpus

# coverage 確認 (100% 未満では scored 集計に進まない)
uv run spotlight-lab benchmark coverage

# dev 実行 → sealed test (1 回のみ。2 回目はガードが拒否する)
uv run spotlight-lab benchmark run --split dev
uv run spotlight-lab benchmark run --split test

# report 再生成 (保存済み JSON から決定論的に再作成)
uv run spotlight-lab benchmark report --in-dir results/benchmark-2026-12-16
```

- 成果物: `datasets/benchmark_fallback_{members,qrels_dev,qrels_test}.json`、`experiments/benchmark-fallback-2026-12-16.json` (凍結 manifest)、`results/benchmark-2026-12-16/` (dev/test/coverage/meta/report/sealed_runs)。
- 確定ポリシー (G2 レビューで凍結): 主指標 Hit@100・tie-break MRR@100→latency 低、K=100・rel=1・fusion `concat-dedup-first`・unjudged `report-only` (Judged@K を併記し、低い campaign の結論は割り引く)、予算 (max_queries 1 / timeout 30s / cost 0)、dev/test は topic 単位・事前凍結 (dev 8 / test 4)。
- 注意: BM25/TF-IDF 参照系は Spotlight と情報・索引・計算が異なる外部参照であり、一致を前提にしない。README §1 の歴史値はベースラインに転用しない。

## 8. optimize 実行手順 (T3)

> 実績日: 2026-12-16。フォールバック benchmark の dev split のみを使う。sealed test は実行しない (別コマンド `benchmark run --split test` のみ。今回 T3 では新規実行なし)。

```bash
# 凍結 config の確認 (予算・split・search space。max_trials=12 / wallclock 900s / cost 0、dev 固定)
cat configs/optimize-fallback-dev-2026-12-16.json

# 3 方式を同一空間・同一予算で実行 (各 13 行 = baseline + 12 提案)
uv run spotlight-lab optimize --proposer grid --out-dir results/optimize-2026-12-16-grid
uv run spotlight-lab optimize --proposer random --out-dir results/optimize-2026-12-16-random
uv run spotlight-lab optimize --proposer stub --out-dir results/optimize-2026-12-16-stub

# 縮小実行の例 (--trials は縮小のみ可。拡大は拒否される)
uv run spotlight-lab optimize --proposer grid --trials 4 --out-dir /tmp/opt-smoke
```

- 成果物 (各 out-dir): `ledger.jsonl` (13 行)・`summary.json`・`report.md`・`best.json`・`manifest.json`・`coverage.json`。best 戦略は `strategies/optimize-fallback-dev-2026-12-16-{grid,random,stub}-best.json` に versioned 保存する。
- 実測 (2026-12-16、OS build 25E253、coverage 1.0、snapshot `cf39e80d5a306fee`、metric engine `ir_measures` 0.4.3): grid/random/stub いずれも dev Hit@100 0.875 → 1.0 に改善。best は grid trial 3 (`filename/tokens/3/FSName+TextContent/AND`、MRR 0.9)、random trial 4 (同形で max_terms 5、MRR 0.9)、stub trial 11 (`filename+body/tfidf/5/FSName+TextContent/OR`、MRR 0.642)。baseline A は残す。
- 注意: 同一クエリでも観測順序が benchmark 時と変わることがある (例: baseline OR の dev MRR が benchmark 時 0.875 → optimize 時 0.575。Hit@100 は 0.875 で安定)。MRR の tie-break は順序ノイズを含むため、採否の主根拠は Hit@100 とする。詳細は implementation-plan の T3 記録を参照。
- 禁止: optimizer 経路での sealed 実行 (config に test を渡すと起動拒否)、`mdutil -E` 等の reindex、volume 外への書込み・探索、probe/benchmark corpus の変更。

## 9. T4 対照実験の実行手順 (contrast)

> 実績日: 2026-12-16。T3 best 決定論戦略を anchor に、PRF-inspired / query2doc-inspired (distill/naive) を同一 budget 上限・同一指標で対照する dev-only campaign。sealed test は実行しない。

```bash
# 凍結条件の確認 (T4 manifest は新規 P2 分岐。T2 manifest は変更しない)
cat experiments/optimization-t4-2026-12-16.json
cat configs/optimize-t4-dev-2026-12-16.json

# 対照実行 (anchor=T3 grid best、grid 列挙で 3 arms、各 ledger 4 行)
uv run spotlight-lab optimize \
  --config configs/optimize-t4-dev-2026-12-16.json \
  --strategy strategies/optimize-fallback-dev-2026-12-16-grid-best.json \
  --proposer grid --out-dir results/optimization-2026-12-16

# remote 経路の skip 確認はオフラインテストで (鍵なし環境での実機実行は不要)
uv run pytest tests/test_rewriters.py -q
```

- 成果物 (`results/optimization-2026-12-16/`): `ledger.jsonl`・`summary.json`・`report.md`・`best.json`・`manifest.json`・`coverage.json` に加え、T4 固有の `contrast.json`/`contrast.md` (arm 対照表・distill-vs-naive・日本語差分・skip・G4 headroom) と `g4-decision.json` (G4 判定記録) が自動生成される。
- 実測 (2026-12-16、OS build 25E253、coverage 1.0、snapshot `cf39e80d5a306fee`): anchor Hit@100 1.0 / MRR 0.9 → stub-distill 1.0 / 1.0 (採択) / stub-naive 0.0 (AND 過剰限定で全空) / prf 0.875 (feedback drift 1 件、latency 約 3x)。cost 0.0。実 LLM 効果は未測定 (stub 経路のみ)。
- 注意: T4 manifest の `max_queries_per_topic: 2` は T2 予算の変更ではなく新規 campaign の凍結値 (PRF の feedback+final 2 round 用。全 arm 同一上限)。metric engine は stdlib-fallback で完走し、凍結 ledger の再計算で `ir_measures` 0.4.3 と一致を確認した。
- 禁止: sealed 実行 (`sealed_runs.jsonl` は 1 のまま)、T2 manifest・evaluator・qrels・corpus の変更、`mdutil -E` 等の reindex、volume 外への書込み・探索。

## 10. Robust04 D2D campaign の実行手順 (non-LLM)

> 実施日: 2026-12-20。owner が NIST agreement を取得済みの既存 host corpus を読み取り専用で使い、seed-42 100-input D2D pilot の 80 dev / 20 held-out split を評価する。LLM・外部 API・TPE は使わない。制限データ本体、ID、本文、qrels 行は repo 外で処理し、公開成果物は aggregate・hash・strategy・metrics のみ。

```bash
# 前提: owner が用意した読み取り専用の Robust04 入力と、repo 外の private 作業ディレクトリ
export ROBUST04_AUTHORIZED_ROOT=<authorized robust04 root>
export ROBUST04_CORPUS=$ROBUST04_AUTHORIZED_ROOT/corpus
export ROBUST04_QRELS=$ROBUST04_AUTHORIZED_ROOT/datasets/robust04/qrels.robust2004.txt
export ROBUST04_MANIFESTS=$ROBUST04_AUTHORIZED_ROOT/manifests
export ROBUST04_PRIVATE_INPUTS=<private scratch dir outside repo and corpus>
export ROBUST04_IDF_CACHE=<private scratch dir>/robust04-idf-cache.json

# 1. inventory validator (aggregate-only)
uv run python datasets/prepare_robust04.py \
  --authorized-root "$ROBUST04_AUTHORIZED_ROOT" \
  --corpus-root "$ROBUST04_CORPUS" \
  --qrels-file "$ROBUST04_QRELS"

# 2. private D2D inputs/split を repo 外に生成 (再生成可能な hash 付き)
uv run python datasets/generate_d2d_pilot.py \
  --source-manifest "$ROBUST04_MANIFESTS/d2d-seed42-100.json" \
  --expected-source-sha256 395c0966d624819f360eea8d979f18b4daa5364ae6587bf679603c878473e64b \
  --qrels-file "$ROBUST04_QRELS" \
  --corpus-root "$ROBUST04_CORPUS" \
  --private-output-dir "$ROBUST04_PRIVATE_INPUTS"

export ROBUST04_D2D_MEMBERS_DEV="$ROBUST04_PRIVATE_INPUTS/members_dev.json"
export ROBUST04_D2D_QRELS_DEV="$ROBUST04_PRIVATE_INPUTS/qrels_dev.json"

# 3. 同一 config・同一予算で3 proposerを逐次実行 (各 fresh out-dir)
uv run spotlight-lab optimize --config configs/optimize-robust04-dev.json \
  --proposer grid --out-dir results/robust04-d2d-dev-v1-grid
uv run spotlight-lab optimize --config configs/optimize-robust04-dev.json \
  --proposer random --out-dir results/robust04-d2d-dev-v1-random
uv run spotlight-lab optimize --config configs/optimize-robust04-dev.json \
  --proposer stub --out-dir results/robust04-d2d-dev-v1-stub

# 4. dev 選択後、held-out を一回だけ評価 (marker により再実行拒否)
mkdir -p results/robust04-heldout
uv run spotlight-lab robust04-heldout \
  --qrels "$ROBUST04_PRIVATE_INPUTS/qrels_test.json" \
  --members "$ROBUST04_PRIVATE_INPUTS/members_test.json" \
  --root "$ROBUST04_CORPUS" \
  --manifest datasets/robust04_manifest.json \
  --baseline strategies/baseline-a.json \
  --best results/robust04-d2d-dev-v1-grid/best.json \
  --idf-cache "$ROBUST04_IDF_CACHE"
```

- 固定条件: 528,155 文書、249 labeled topics（公式250のうち1は unscorable、非関連扱いしない）、D2D 100-input pilot、80 dev / 20 held-out（seed 20261220、64 topic-connected components）。coverage は各 input の body token + exact filename の scoped positive control で 100/100（batch 20、worker 1）。
- 最適化条件: 4 戦略（`filename+body` × `tokens`/`tfidf` × `max_terms` 3/5、fields `FSName+TextContent`、OR）、max_trials 4 / max_wallclock_s 1800 / cost 0、baseline は strategy A（空間外の anchor）。検索は `max_search_workers=4`、manifest の `max_search_paths=101`（観測順 top-100 を保つ cap）。global IDF cache は同一 snapshot で一度だけ作成し、dev/held-out で共有する。
- 実測 (metric engine `ir_measures` 0.4.3): dev baseline Hit@100 0.1。grid best tfidf/3 (`c92eaa140905bc25`) Hit@100 0.4125 / MRR@100 0.04423、stub も同一 hash を選択 (MRR 0.04254)、random best tfidf/5 (`cb086d79d2867073`) 0.35。held-out (20 inputs、1回) baseline Hit@100 0.2 / MRR 0.00476 vs candidate 0.25 / 0.03601。held-out の差は小さく、n=20・低 Judged@100 のため一般化の主張はしない。
- 成果物: `results/robust04-d2d-dev-v1-{grid,random,stub}/`、`results/robust04-heldout/one-shot.json`、`datasets/robust04_manifest.json`、`configs/optimize-robust04-dev.json`。
- 禁止: 既存 corpus の変更・コピー、再索引 (`mdutil -E` / `mdimport`)、unscoped `mdfind`、private ID/本文/qrels 行の repo・GitHub・公開 report への出力、held-out の再実行。
