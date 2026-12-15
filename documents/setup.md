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
