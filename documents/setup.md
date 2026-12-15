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
