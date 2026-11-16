# 衝突するNinjaソースでの焼きなまし実験

取得元：[Ninja v1.12.1](https://github.com/ninja-build/ninja/tree/2daa09ba270b0a43e1929d29b073348aa985dfaa)。固定コミット `2daa09ba270b0a43e1929d29b073348aa985dfaa` の未変更ソース8件。

対象：`build_log.cc`, `deps_log.cc`, `disk_interface.cc`, `eval_env.cc`, `graph.cc`, `state.cc`, `util.cc`, `string_piece_util.cc`。

全ソースは単独コンパイルで成功。対照実験では `build_log.cc + deps_log.cc` と8ソースの全体合体の両方が失敗した。主因は `kFileSignature`・`kCurrentVersion` の名前探索の曖昧さ。

## 探索条件

評価値はグループ数のみ。衝突やリスクへのペナルティは使わない。移動・交換・統合・分割・順序変更を等確率で選ぶ。開始温度1.442695、終了温度0.02の指数冷却。20,000反復または30秒、コンパイル上限100回。単独ジャンボの初期確認は探索時間から除外。

探索中の候補は高速チェッカーでの暫定的な正当性。予測失敗なら棄却する。確認済み最良グループ数を更新する候補だけ実コンパイルし、失敗なら不正として棄却する。最終出力は全グループが確認済み。さらに独立に再コンパイルした。

| seed | グループ数 | 試行数 | 同点採用 | 悪化採用 | 高速判定で棄却 | 確認コンパイル | 最終再確認 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| 0 | 8 → 2 | 20000 | 8728 | 52 | 7303 | 16 | 全グループ成功 |
| 1 | 8 → 2 | 20000 | 8871 | 119 | 7023 | 15 | 全グループ成功 |
| 2 | 8 → 2 | 20000 | 8723 | 11 | 7251 | 20 | 全グループ成功 |

初回Clang解析（全seedで共用）：45.723秒。確認コンパイル件数は各seedの初期単独ジャンボ8回を含み、最終再確認は別途行った。

## 分割結果と改善履歴

### seed 0

改善履歴：8個（反復0） → 7個（反復3） → 6個（反復4） → 5個（反復7） → 4個（反復8） → 3個（反復9） → 2個（反復14）

- グループ1：build_log.cc → state.cc → graph.cc → util.cc → string_piece_util.cc
- グループ2：eval_env.cc → disk_interface.cc → deps_log.cc

総時間 22.488秒、うち確認コンパイル 16.134秒。終了理由 `iterations`。

### seed 1

改善履歴：8個（反復0） → 7個（反復8） → 6個（反復9） → 5個（反復10） → 4個（反復15） → 3個（反復17） → 2個（反復20）

- グループ1：build_log.cc → disk_interface.cc → string_piece_util.cc → util.cc → eval_env.cc
- グループ2：graph.cc → state.cc → deps_log.cc

総時間 20.643秒、うち確認コンパイル 14.292秒。終了理由 `iterations`。

### seed 2

改善履歴：8個（反復0） → 7個（反復2） → 6個（反復5） → 5個（反復6） → 4個（反復11） → 3個（反復24） → 2個（反復32）

- グループ1：state.cc → deps_log.cc → eval_env.cc → disk_interface.cc → util.cc
- グループ2：graph.cc → build_log.cc → string_piece_util.cc

総時間 25.586秒、うち確認コンパイル 19.345秒。終了理由 `iterations`。

## この実験で分かること・限界

実際に衝突するコードから、グループ数だけを目的にしてコンパイルが通る分割を得られた。悪化遷移の採用が記録されており、固定分割やランダム並べ替えだけの実験ではない。

この小規模な例では早期に2グループへ到達した。山登りや貪欲法との同条件比較は未実施で、焼きなましの優位性や大規模での効果は未証明。確認済み最良解は2グループだが、全順序を探索しておらず最適性の証明はしていない。Ninja全体のリンク・テストも対象外。高速チェッカーの誤判定で探索可能な解を見逃す可能性は残る。

## 再現

```sh
python3 tests/run_ninja_anneal.py
python3 tests/report_ninja_anneal.py
```

Clang 18 / C++17 / -O0、標準C++ヘッダーはGCC 13を指定。固定チェックアウト `.tmp/external/ninja` が必要。CLIで別のプロジェクトを試すには README の `--optimize` を参照。

[HTML](../reports/ninja-anneal.html) · [JSON](../reports/ninja-anneal.json)
