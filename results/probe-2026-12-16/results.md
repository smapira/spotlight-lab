# Phase 1A probe 結果

coverage: 35/35 (100.0%, converged=True)

順序は観測順序であり、Spotlight 内部のランキングを示すものではない。

> **T1-02 訂正・追補:** `attr-05` / `attr-06` の 0 件は、当時の `.txt`
> fixtures で `mdls` が Title / Keywords の値を返していなかった条件での
> 結果である。これを「属性検索不可」の証拠とは扱わない。別形式の既知 metadata
> fixture を使った追試も、新規 fixture root 自体が indexing poll に収束せず、
> `mdls` の値確認前提を満たせず、この試行は未判定である。一方、別の volume-root
> RTF 試行では既知 Title / Keywords 値を `mdls` で確認し、それぞれの属性 query
> が fixture を返すことを親 worktree で直接実行・再実行して確認した。この陽性結果は
> 当該 RTF route に限定する。
> Raw capture (`attrs.json`) は変更せず保持する。試行ごとの詳細と provenance:
> [`results/attribute-reprobe-2026-12-19/`](../attribute-reprobe-2026-12-19/)。

## 属性可用性 (T1-02)

| probe | query | returned | expected | verdict | latency_s |
|---|---|---|---|---|---|
| attr-01 | `kMDItemFSName == "*labinvoice-042*"cd` | attrfn-labinvoice-042.txt | attrfn-labinvoice-042.txt | as-expected | 0.051 |
| attr-02 | `kMDItemTextContent == "*SpotlightLabProbe*"cd` | generic-body-01.txt | generic-body-01.txt | as-expected | 0.048 |
| attr-03 | `kMDItemTextContent == "SpotlightLabProbe"cd` | generic-body-01.txt | — | recorded | 0.048 |
| attr-04 | `kMDItemDisplayName == "*labinvoice-042*"cd` | attrfn-labinvoice-042.txt | — | recorded | 0.049 |
| attr-05 | `kMDItemTitle == "*SpotlightLabProbe*"cd` | (none) | — | recorded | 0.046 |
| attr-06 | `kMDItemKeywords == "*SpotlightLabProbe*"cd` | (none) | — | recorded | 0.047 |
| attr-07 | `kMDItemContentType == "public.plain-text"` | bool-07.txt<br>freq-once.txt<br>freq-dense.txt<br>short-doc.txt<br>long-doc.txt<br>rare-word.txt<br>place-start.txt<br>place-end.txt<br>old-doc.txt<br>new-doc.txt<br>attrfn-labinvoice-042.txt<br>generic-body-01.txt<br>generic-body-02.txt<br>kind-check.txt<br>paris.txt<br>Paris-guide.txt<br>paris-france.txt<br>comparison.txt<br>cat.txt<br>cut.txt<br>cart.txt<br>cafe.txt<br>quotetest.txt<br>bool-01.txt<br>bool-02.txt<br>bool-03.txt<br>bool-04.txt<br>bool-05.txt<br>bool-06.txt<br>format-note.txt<br>english-invoice.txt<br>japanese-seikyu.txt<br>seikyu-lab-請求書-07.txt<br>english-lab-invoice-07.txt | — | recorded | 0.053 |
| attr-08 | `kMDItemKind == "*text*"cd` | bool-07.txt<br>freq-once.txt<br>freq-dense.txt<br>short-doc.txt<br>long-doc.txt<br>rare-word.txt<br>place-start.txt<br>place-end.txt<br>old-doc.txt<br>new-doc.txt<br>attrfn-labinvoice-042.txt<br>generic-body-01.txt<br>generic-body-02.txt<br>kind-check.txt<br>paris.txt<br>Paris-guide.txt<br>paris-france.txt<br>comparison.txt<br>cat.txt<br>cut.txt<br>cart.txt<br>cafe.txt<br>quotetest.txt<br>bool-01.txt<br>bool-02.txt<br>bool-03.txt<br>bool-04.txt<br>bool-05.txt<br>bool-06.txt<br>format-note.txt<br>english-invoice.txt<br>japanese-seikyu.txt<br>seikyu-lab-請求書-07.txt<br>english-lab-invoice-07.txt | — | recorded | 0.048 |
| attr-09 | `kMDItemTextContent == "*SpotlightLabProbe*"` | generic-body-01.txt | — | recorded | 0.045 |
| attr-10 | `kMDItemTextContent == "*SpotlightLabProbe*"c` | generic-body-01.txt | — | recorded | 0.046 |
| attr-11 | `kMDItemTextContent == "*SpotlightLabProbe*"d` | generic-body-01.txt | — | recorded | 0.048 |

順序は観測順序であり、Spotlight 内部のランキングを示すものではない。

## 一致意味 (T1-03)

| probe | query | returned | expected | verdict | latency_s |
|---|---|---|---|---|---|
| match-01 | `kMDItemTextContent == "paris"cd` | paris.txt<br>Paris-guide.txt | — | recorded | 0.046 |
| match-02 | `kMDItemTextContent == "*paris*"cd` | paris.txt<br>Paris-guide.txt<br>paris-france.txt<br>comparison.txt | — | recorded | 0.049 |
| match-03 | `kMDItemTextContent == "paris*"cd` | paris.txt<br>Paris-guide.txt<br>paris-france.txt | — | recorded | 0.046 |
| match-04 | `kMDItemTextContent == "*paris"cd` | paris.txt<br>Paris-guide.txt | — | recorded | 0.045 |
| match-05 | `kMDItemTextContent == "*Paris*"cd` | paris.txt<br>Paris-guide.txt<br>paris-france.txt<br>comparison.txt | — | recorded | 0.047 |
| match-06 | `kMDItemTextContent == "*paris*"cd` | paris.txt<br>Paris-guide.txt<br>paris-france.txt<br>comparison.txt | — | recorded | 0.048 |
| match-07 | `kMDItemTextContent == "*paris*"` | paris.txt<br>paris-france.txt<br>comparison.txt | — | recorded | 0.046 |
| match-08 | `kMDItemTextContent == "c?t"cd` | (none) | — | recorded | 0.047 |
| match-09 | `kMDItemTextContent == "*cafe*"cd` | cafe.txt | — | recorded | 0.047 |
| match-10 | `kMDItemTextContent == "*café*"cd` | cafe.txt | — | recorded | 0.047 |
| match-11 | `kMDItemTextContent == "*cafe*"` | (none) | — | recorded | 0.048 |
| match-12 | `kMDItemTextContent == "*said \"hello\"*"cd` | (none) | — | recorded | 0.046 |
| match-13 | `kMDItemFSName == "*paris*"cd` | paris.txt<br>Paris-guide.txt<br>paris-france.txt<br>comparison.txt | — | recorded | 0.047 |
| match-14 | `kMDItemTextContent == "c*t"cd` | cat.txt<br>cut.txt<br>cart.txt | cat.txt<br>cut.txt<br>cart.txt | as-expected | 0.049 |
| match-15 | `kMDItemFSName == "ca?.txt"cd` | (none) | — | recorded | 0.047 |
| match-16 | `(kMDItemTextContent == "*said*"cd && kMDItemTextContent == "*hello*"cd)` | quotetest.txt | quotetest.txt | as-expected | 0.048 |

順序は観測順序であり、Spotlight 内部のランキングを示すものではない。

## boolean 合成 (T1-04)

| probe | query | returned | expected | verdict | latency_s |
|---|---|---|---|---|---|
| bool-01 | `(kMDItemTextContent == "*author-aoi*"cd && kMDItemTextContent == "*kind-alpha*"cd)` | bool-01.txt | bool-01.txt | as-expected | 0.049 |
| bool-02 | `(kMDItemTextContent == "*author-aoi*"cd || kMDItemTextContent == "*author-ren*"cd)` | bool-01.txt<br>bool-02.txt<br>bool-03.txt<br>bool-04.txt<br>bool-05.txt | bool-01.txt<br>bool-02.txt<br>bool-03.txt<br>bool-04.txt<br>bool-05.txt | as-expected | 0.049 |
| bool-03 | `((kMDItemTextContent == "*author-aoi*"cd || kMDItemTextContent == "*author-ren*"cd) && (kMDItemTextContent == "*kind-alpha*"cd || kMDItemTextContent == "*kind-beta*"cd))` | bool-01.txt<br>bool-02.txt<br>bool-03.txt<br>bool-04.txt | bool-01.txt<br>bool-02.txt<br>bool-03.txt<br>bool-04.txt | as-expected | 0.048 |
| bool-04 | `(kMDItemTextContent == "*author-aoi*"cd && kMDItemTextContent == "*no-such-token-zzz*"cd)` | (none) | — | as-expected | 0.049 |
| bool-05 | `(kMDItemTextContent == "*filler*"cd || kMDItemTextContent == "*generic*"cd)` | attrfn-labinvoice-042.txt<br>kind-check.txt<br>paris.txt<br>cat.txt<br>bool-05.txt<br>bool-06.txt<br>freq-once.txt<br>freq-dense.txt<br>long-doc.txt<br>english-lab-invoice-07.txt | — | recorded | 0.049 |

順序は観測順序であり、Spotlight 内部のランキングを示すものではない。

## テキスト・文脈 (T1-05)

| probe | query | returned | expected | verdict | latency_s |
|---|---|---|---|---|---|
| text-01 | `kMDItemTextContent == "*freqtoken-dense-21*"cd` | freq-once.txt<br>freq-dense.txt | freq-once.txt<br>freq-dense.txt | as-expected | 0.049 |
| text-02 | `kMDItemTextContent == "*lentoken-shared-33*"cd` | short-doc.txt<br>long-doc.txt | short-doc.txt<br>long-doc.txt | as-expected | 0.047 |
| text-03 | `kMDItemTextContent == "*hapax-rareword-55*"cd` | rare-word.txt | rare-word.txt | as-expected | 0.046 |
| text-04 | `kMDItemTextContent == "*edgetoken-place-77*"cd` | place-start.txt<br>place-end.txt | place-start.txt<br>place-end.txt | as-expected | 0.045 |
| text-05 | `kMDItemTextContent == "*timetoken-stamp-88*"cd` | old-doc.txt<br>new-doc.txt | old-doc.txt<br>new-doc.txt | as-expected | 0.046 |
| text-06 | `kMDItemTextContent == "*formattoken-mixed-91*"cd` | format-note.md<br>format-note.txt | format-note.md<br>format-note.txt | as-expected | 0.045 |
| text-07 | `kMDItemTextContent == "*EN-0707*"cd` | english-invoice.txt<br>english-lab-invoice-07.txt | english-invoice.txt<br>english-lab-invoice-07.txt | as-expected | 0.048 |
| text-08 | `kMDItemTextContent == "*請求書番号*"cd` | (none) | japanese-seikyu.txt<br>seikyu-lab-請求書-07.txt | missing-expected | 0.046 |
| text-09 | `kMDItemFSName == "*請求書*"cd` | seikyu-lab-請求書-07.txt | seikyu-lab-請求書-07.txt | as-expected | 0.046 |
| text-10 | `kMDItemTextContent == "*JP-0707*"cd` | japanese-seikyu.txt | japanese-seikyu.txt<br>seikyu-lab-請求書-07.txt | missing-expected | 0.046 |
| text-11 | `kMDItemTextContent == "*費用*"cd` | japanese-seikyu.txt | japanese-seikyu.txt | as-expected | 0.046 |

順序は観測順序であり、Spotlight 内部のランキングを示すものではない。

## 索引安定性 (T1-06)

| probe | runs | set_agreement | order_agreement | p50_s | p95_s | mean_s |
|---|---|---|---|---|---|---|
| stab-01 | 10 | 1.0 | 1.0 | 0.0477 | 0.0487 | 0.0475 |
| stab-02 | 10 | 1.0 | 1.0 | 0.0488 | 0.0525 | 0.0494 |
| stab-03 | 10 | 1.0 | 1.0 | 0.0473 | 0.0483 | 0.0474 |

順序は観測順序であり、Spotlight 内部のランキングを示すものではない。
