# OCCT 実験の再現

対象は Open CASCADE Technology 7.8.1、コミット
`bd2a789f15235755ce4d1a3b07379a2e062fdc2e`。
上流: https://github.com/Open-Cascade-SAS/OCCT

```sh
git clone --depth 1 --branch V7_8_1 --filter=blob:none --sparse \
  https://github.com/Open-Cascade-SAS/OCCT.git /tmp/jbh-occt
git -C /tmp/jbh-occt sparse-checkout set src adm
python3 tests/run_occt_anneal.py --size 339 --seconds 180 --jobs 8
python3 tests/run_occt_anneal.py --size 1186 --seconds 300 --jobs 8
python3 tests/report_occt_anneal.py out/occt-339-0.json out/occt-1186-0.json
```

二つの実験を同時実行しない。解析・コンパイルはそれぞれ最大8ワーカー。
単独コンパイルが失敗した入力を黙って除外しない。

339ファイルは `TKernel` (130) と `TKMath` (209)。1,186ファイルはさらに
`TKG2d` (36)、`TKG3d` (81)、`TKGeomBase` (288)、`TKBRep` (77)、
`TKGeomAlgo` (365) を含む。各ターゲットの `PACKAGES` を宣言順に読み、
各パッケージの全 `.cxx` をファイル名順で採用する。恣意的な衝突除去や
上流コードの変更はしない。339は1,186の先頭部分集合。

対象ターゲットのソース群を共通のコンパイル条件で合体する実験。
元の複数ライブラリを置き換えてリンクする統合ビルドではない。
ヘッダーは `/tmp/jbh-occt-include` に元ファイルへのリンクを作り、
上流のフラットな公開ヘッダー配置に対応する。初回解析の依存ファイルと
シンボル位置はリンク先の物理パスへ正規化する。

測定環境のClangがGCC 14の欠けた標準ヘッダーを選ぶ問題を避けるため、
スクリプトは `--gcc-install-dir=/usr/lib/gcc/x86_64-linux-gnu/13` を指定する。
別環境ではスクリプトの `analyzer` に、その環境の標準ヘッダーを使う設定を
指定する。C++17、`-O0`、通常のオブジェクト生成（構文検査のみではない）。
コンパイルのタイムアウトは180秒。初期単独確認もコンパイル予算に含む。

解析キャッシュは `/tmp/jbh-occt-profiles`。339の直後に1,186を初めて実行すると
339ファイル分を再利用する。再実行では準備済みの全入力を再利用できる。
実際の再利用数をレポートの `cache_hits` に記録する。完全な初回解析を測る場合は
キャッシュディレクトリを別途退避してから実行する。

出力は `out/occt-<size>-<seed>.json`、誤判定の原データは
`out/false-passes/occt-*.jsonl`。ソース全文を含むログは上流ライセンスに従い
管理する。公開レポートには主に診断・順序・測定値を収録する。

## 7ライブラリの分割から利用側のリンクまで検証する

上記と同じ OCCT チェックアウトを用意し、Jumbo Build Helper のリポジトリ直下で実行する。
測定環境は Linux x86-64、Python 3、Clang 18（clang++-18 と clang-18）、
GCC 13 の標準ライブラリ、GNU ar と GNU 互換リンカー。出力先には新しいディレクトリを指定する。

```sh
python3 tests/run_occt_library_build.py /tmp/jbh-occt /tmp/occt-library-build
```

各ライブラリの設定、探索結果、ログ、ジャンボソース、オブジェクト、アーカイブを
出力先に保存する。全体の集計は rows.json に保存する。
[1,186ファイルの実測結果](../reports/occt-library-build.md)
