# Bullet の実コードから改善した簡易判定

`32f970f` の8並列実験で記録した5件を、同じ依存ファイル・コンパイラ引数で再実行した。
全5件の実コンパイル失敗を再現し、修正後は全5件を簡易判定でも失敗と予測した。
入力変更・再現不能は0件。結果は `reports/bullet-false-pass-replay.json`。

- 2件: `gim_box_collision.h` と `btBoxCollision.h` にある
  `btCompareTransformsEqual` の再定義。
- 3件: `gim_contact.h` と `btContactProcessingStructs.h` にある
  `GIM_CONTACT` の再定義。

従来は主ソースの宣言だけを衝突判定に使っていた。修正後は異なるヘッダー内の
関数・型の定義も照合し、先行する単純な否定条件のガードによる定義の
抑制を考慮する。グループ全体の順序を使い、失敗ペアとして無条件に禁止しない。
同じ物理ヘッダーの宣言を重複カウントしない。

小さい回帰テストでは `A → B` 成功、`B → A` 失敗、先にAを読む別ソースCが
ある `C → B → A` 成功を関数・型の両方で確認した。実コンパイル結果と一致。
これは5件の修正であり、任意のマクロや条件分岐への完全対応を意味しない。

再現:

```sh
gzip -dc reports/bullet-false-passes.jsonl.gz > out/bullet-recorded-failures.jsonl
python3 tests/replay_false_passes.py out/bullet-recorded-failures.jsonl
python3 -m unittest discover -s tests -p 'test_*.py'
```

ログの絶対パスと依存ファイルハッシュが一致する元の実験環境が必要。
別環境への自動パス変換は行わず、入力が変われば `input_changed` とする。

## 最終版での再確認

最終チェッカー `fe6b73c` でも、保存済み失敗5件を実コンパイルで再現して全件検出。
さらに97ソースの最終1グループを正しく成功と予測し、実コンパイルも成功した。
詳細は `reports/bullet-false-pass-replay.json`。
