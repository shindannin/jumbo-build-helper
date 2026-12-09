# Jumbo Build Helper

普段使うオプションは `python -m jumbo_helper --help`、詳細設定・診断・互換オプションを含む全一覧は `python -m jumbo_helper --help-all` で確認できます。

C++ソースをできるだけ少ないジャンボファイル（Unity Buildの翻訳単位）にまとめる、焼きなまし法による分割探索ツール。`easy_jumbo` とは独立したプロジェクト。

確認コンパイラはGCC・VC++・Clangに対応する。既定モードでは初回にClangで単独解析し、探索中はメモリ上の簡易判定を使う。`--checker compiler` ならClangなしで実コンパイルだけを使って探索できる。**確認済みベストを更新しうる候補だけ**を外部コンパイラで検証する。確認中も探索を続け、実際にコンパイルが通った分割だけを最終結果として返す。

現在は実験用アルファ版。実装はMITライセンス。Python 3.10以降と対象コードを通常コンパイルできる環境が必要。高速な索引判定には追加でClangが必要。Pythonの外部実行時依存パッケージはない。

**[詳しい使い方・CLI全引数・VC++の.props設定について](USAGE.md)**

解析・コンパイルの進捗と成功／失敗は `out/run.log` に記録する。
対話コンソールでは実行中の状態を1行で更新し、終了時に統計を表示する。
処理段階ごとの進捗バーを表示し、失敗・タイムアウト時は診断も画面に表示する。
詳細をスクロール表示したい場合は `--console scroll` を指定する。
長時間処理中も10秒ごとに稼働状況を表示し、失敗時には対象ソースと診断全文を残す。
`--log-file` と `--progress-interval` で保存先・表示間隔を指定できる。
`--resume 前回結果.json` を指定すると、前回ベストの分割を再確認して初期解に使う。
表示確認には `python examples/progress_demo.py --compiler msvc` で低速デモを実行できる。
簡易判定の誤棄却を調べるには `--audit-rejections 20` を指定する（探索後に追加コンパイル）。実行例と結果の見方は下の「誤棄却ケースの収集」を参照。

探索中のコンパイル条件は設定JSONの `compiler` で指定し、最終ビルドには指定したプロジェクトの `.props` と `.vcxproj` が適用されます。

**通常の `--optimize` はリンク検証と自動修復まで行います。** 設定JSONの `final_build.project` にジャンボ化する静的ライブラリの `.vcxproj`、`final_build.consumer` にそれを直接リンクする EXE/DLL の `.vcxproj` を指定します。多重定義が出たら定義元を単独化して再リンクし、成功した分割を出力します。利用側がない場合や GCC/Clang 単体でグループのコンパイルまで確認する場合は `--compile-only` を指定します。[設定とコマンド例](USAGE.md#実プロジェクトで最終検証)

すでにリンクに失敗した分割には `--resume out/jumbo/manifest.json --link-log build.log --anneal off` を使えます。リンク診断が指すジャンボ内で定義元の .cpp を探し、該当ファイルを単独コンパイルして、静的ライブラリと指定した EXE/DLL のリンクを検証します。元の .cpp を「ビルドから除外」にした VC++ プロジェクトにも対応します。[保存したリンクログから修復する手順](USAGE.md#保存したリンクログから修復する)

## クイックスタート

Visual Studio 2022 の x64 開発者コマンドプロンプトでリポジトリのルートから実行できます。同梱例では `App.exe` が `Core.lib` を使います。[設定例](examples/msvc.json)

```bat
python -m jumbo_helper --config examples/msvc.json --checker compiler --optimize --initializer split --anneal off --jobs 8 --output-dir out/jumbo-vc --result-file out/result-vc.json
```

Linux で同じ3つのソースのコンパイルを確認する例です。

```sh
python3 -m pip install .
jumbo-build-helper --config examples/check.json --optimize --compile-only \
  --jobs 8 --analysis-jobs 8 --iterations 20000 --search-seconds 30 \
  --failure-log out/false-passes.jsonl \
  --output-dir out/jumbo > out/result.json
```

先に `mkdir -p out` を実行する。インストールせず `python3 -m jumbo_helper` でも実行できる。

`result.json` の `best_groups` が、各ジャンボファイルに含めるソースの順序付き一覧。`--output-dir` を指定すると、この順序の `.cpp` と `manifest.json` を生成する。出力先には未作成のディレクトリを指定する。既存ファイルを上書きせず、元ソースも変更しない。

```cpp
// best_groups の1グループを翻訳単位にする例
#include "/project/src/a.cpp"
#include "/project/src/c.cpp"
```

## 対象コードとコンパイラの指定

設定例:

```json
{
  "analyzer": ["clang++", "-std=c++17", "-I/project/include"],
  "compiler": ["clang++", "-std=c++17", "-I/project/include", "-O0", "-c", "{source}", "-o", "{object}"],
  "sources": ["src/a.cpp", "src/b.cpp", "src/c.cpp"],
  "final_build": {"project": "Core/Core.vcxproj", "consumer": "Editor/Editor.vcxproj"},
  "timeout_seconds": 120
}
```

- `sources` は設定ファイルのディレクトリから解決する。
- `final_build` の2つのプロジェクトパスも設定ファイル基準。構成とプラットフォームの既定値は `Release` と `x64`。
- `analyzer` はClangの引数配列。索引モードの初回解析で使う。`--checker compiler` では不要。
- `compiler` は `{"kind":"gcc|msvc|clang","flags":[...]}` のプリセット、または外部指定の引数配列。`{source}` は生成ジャンボ、`{object}` は出力オブジェクトに置換する。シェルを介さず実行する。
- 解析と確認で言語規格・インクルード・マクロ定義を揃える。引数内の相対パスは `working_directory` 基準。設定を省略した場合は呼び出し元の作業ディレクトリ基準。
- ひとつの設定に含めるソースは、同じコンパイル条件で単独コンパイルできる必要がある。ソースごとに異なるフラグの自動統合や `compile_commands.json` の直接読み込みは未対応。

LinuxのGCC・Clangと、WindowsのVC++で動作確認済み。コンパイラ固有の拡張でClang解析が通らない場合は `--checker compiler` を使う。具体的な検証環境は [使い方](USAGE.md) を参照。

## 探索と並列処理

初期解の生成方法を選べる。すべて確認済みの分割を返し、`--anneal on/off`で
その後の焼きなましを選択できる。既定は従来通り`single`。

|`--initializer`|方法|
|---|---|
|`single`|初期分割の確認のみ。通常は1ファイル1グループ|
|`greedy`|前から連続追加し、最初の失敗で区切る|
|`bisect`|2・4・8…項目の終端を試し、成功側と失敗側の間を二分／並列分割して絞る|
|`split`|並列数ぶんの範囲を確認し、失敗範囲だけ中央で分割。最後に隣接グループの統合を試す|

全体がまとまりやすいコードで、まず試す例:

```bat
python -m jumbo_helper --config jumbo.json --checker compiler --optimize --initializer split --anneal off --jobs 8 --result-file out\split.json
```

指数探索＋二分探索を試す例:

```bat
python -m jumbo_helper --config jumbo.json --checker compiler --optimize --initializer bisect --anneal off --jobs 8 --result-file out\bisect.json
```

`--anneal on --search-seconds 60`にすると、各方式の結果から焼きなましを続ける。
`bisect`はC++の成否の単調性を保証できないため、最大の成功範囲を見逃す場合がある。
ただし採用するグループはすべて実コンパイル済み。`split`も最少グループ数は保証しない。
大きな失敗コンパイルが重いプロジェクトでは速くなるとは限らない。
`--checker compiler --initializer split`では、既定で事前の単独確認を省略する。
最初に最大`--jobs`個の連続範囲を並列確認し、その後で統合する。従来通り初期グループを先に確認するには
`--initial-check on`を指定する。他の方式・索引モード・`--resume`は既定で事前確認を行う。

事前確認を省略した実行で単独ファイルの失敗が起きた場合は、
`verified=false`、`best_groups=[]`、終了コード2で返す。
成功済みの部分は`partial_groups`、未確認は`unverified_groups`、失敗は`failed_groups`に保存する。
この状態では焼きなましとジャンボ.cpp出力を行わない。ログには対象ファイルと診断が残る。

比較するときは同じソース順・コンパイル条件・事前確認設定を使い、結果の
`initialization.compile_calls`と`initialization_seconds`を比べる。
初期の単独確認回数はこの`compile_calls`には含まない。総回数は従来の`compile_calls`。
実際の事前確認回数は`initial_compile_calls`（省略時0）。旧方式と比較する場合は
`--initial-check on`に揃えるか、事前確認込みの総回数・時間で比較する。

**前から連続して統合する貪欲法**も選べる。対象.cppを設定順に現在のグループへ追加し、
失敗したらそこで区切って、そのファイルから次のグループを始める。以前のグループには戻らない。
例えばABが失敗したらAを確定し、次はBCを試す。
`--jobs`個まで連続した追加候補を先行コンパイルし、前から順に採用する。
AB・ABCを同時に確認してABCだけ成功しても、ABの失敗を優先して区切る。
失敗判明時に開始済みの先行確認は完了させるため、無駄になるコンパイルはありうる。

VC++で貪欲法だけを使う例（`jumbo.json`は自分の設定）:

```bat
python -m jumbo_helper --config jumbo.json --checker compiler --optimize --initializer greedy --anneal off --jobs 8 --result-file out\greedy.json
```

貪欲法の結果から、さらに焼きなましで改善する例:

```bat
python -m jumbo_helper --config jumbo.json --checker compiler --optimize --initializer greedy --anneal on --jobs 8 --search-seconds 60 --result-file out\greedy-sa.json
```

既定は従来通り `--initializer single --anneal on`。索引判定を使う場合は
`--checker indexed --analysis-jobs 8` に変更できる。貪欲法での誤棄却も
`--audit-rejections`で収集可能。ただし索引判定の誤棄却が気になる場合は
`--checker compiler`で実コンパイルだけを用いて統合を確認できる。

初期確認・貪欲法・焼きなましは確認結果を共有する。コンパイル回数の上限はない。
貪欲法後の分割を再コンパイルしてから焼きなます必要はない。
`--search-seconds`は焼きなまし部分のみの時間制限。貪欲法の時間は別途表示する。
詳細は[使用ガイド](USAGE.md)を参照。

進捗の `files=35/100 groups=4 run=8/8` は「100ファイル中35ファイルを処理し、
そこまでで4グループを作成、指定した最大8並列のうち8コンパイルが実行中」を表す。
`groups`は未処理ファイルを含まない。最後に実測最大並列数も表示する。
cleanupでは周回・巡回、確認済みペア数、累計統合数を表示する。空いたコンパイル枠には次のペアを投入する。

ゆっくり貪欲法の表示を確認するデモ:

```bat
python examples\progress_demo.py --compiler msvc --initializer greedy --anneal off
```

評価値は**非空グループ数のみ**。衝突数やリスクへの重み付きペナルティは使わない。近傍は移動・交換・統合・分割・順序変更。減少・同数の遷移は正当性フィルター後に受理し、増加は `exp(-増加数 / 温度)` で受理する。既定温度は1.442695から0.02への指数冷却。

|オプション|役割|既定値|
|---|---|---|
|`--jobs`|確認コンパイルの最大同時実行数|8|
|`--analysis-jobs`|初回Clang解析とAST処理のプロセス数|1|
|`--iterations`|近傍試行の上限|20,000|
|`--search-seconds`|探索の時間予算|30秒|
|`--seed`|乱数seed|0|
|`--failure-log`|見逃しを追記するJSONL|`out/false-passes.jsonl`|
|`--output-dir`|検証済みジャンボを出力する新規ディレクトリ|未指定|

コンパイル回数の予算は廃止した。旧コマンドの `--max-compiles N` は削除する。初期解生成は処理完了まで進め、焼きなましは時間・近傍回数で終了する。1回ごとのタイムアウトと回数の統計は残る。

探索中の状態は暫定。現在解より良くなっただけではコンパイルしない。確認済みベストよりグループ数が少ない案を確認待ちに置き、待機候補は最小グループ数の1案に集約する。実行中のジョブは完了させ、結果を再利用する。過去の候補を最大32案保持し、検証成功した改善を拾う。

失敗した順序付きグループを含む解は不正として棄却する。暫定解のそのグループだけを単独ファイルへ分解し、他の暫定グループの探索を続ける。一方、候補内の成功済みグループは再利用する。失敗・未確認のグループを初期確認済みの単独ファイルに戻した別の分割を作り、全グループ検証済みでベストより少なければ保存する。グループ失敗を無条件のペア衝突に一般化しない。タイムアウト・起動エラーはC++の衝突と区別して実行エラーにする。

初期確認は探索時間の予算外。探索終了後も確認待ちの候補と実行中ジョブを処理し、`drain_seconds` として別途報告する。時間予算は全処理のハード上限ではない。非同期の完了順も探索に影響するため、同じseedでも結果の完全再現は保証しない。

## 簡易判定と改善データ

`FastChecker.check_status()` はプロセス起動やファイル読み込みを行わず、索引を照合して成功候補か衝突候補かを返す。探索ではリスクや長い診断文を組み立てない。詳細表示用に `check()`、理由の文章を最大128件に抑える `check_brief()` がある。

主ソースの宣言、非修飾名の参照、マクロ情報に加え、異なるヘッダーの関数・型の定義衝突を調べる。単純な `#ifndef` / `#if !defined` による条件付き定義はグループ全体の順序を考慮する。同じヘッダーの字句情報・本文・同一シンボルを共有し、重複処理とメモリ消費を抑える。 ガード付きヘッダー経由の読み込みと、ガードのない実装ファイルの再インクルードを区別する。数値マクロによる宣言名の破壊、識別子マクロによる型名の隠蔽、引数名の重複、関数形式マクロの引数個数、ガードなしヘッダーの大域static変数、基本型の別名も照合する。

簡易成功・実コンパイル失敗の場合は、ソース順、解析・コンパイラ引数、予測、診断、主ソース全文、依存ファイルのハッシュをJSONLに直ちに保存する。

```sh
python3 tests/replay_false_passes.py out/false-passes.jsonl
```

再検証は `fixed` / `still_missed` / `input_changed` / `not_reproduced` を集計する。全件修正済み以外は非ゼロ終了。依存ヘッダー全文は保存しないため、同じ依存環境が必要。ログは次回探索への自動学習ではなく、判定規則改善用の回帰データとして使う。

`--profile-cache DIR` を指定すると `ProfileCache` に解析結果をJSONで保存する。再利用時に入力ハッシュ、解析引数、実行ファイルの更新情報、作業ディレクトリ、主要なインクルード環境変数を確認する。コンパイララッパーなど外部環境を変更した場合はキャッシュを削除する。セッション中はソース・ヘッダー・設定を固定する。

## 誤棄却ケースの収集

「簡易判定で合体不可とされたが、実際はコンパイルできる」ケースを調べるには
`--audit-rejections N` を指定する。**既定は無効**。探索中に拒否した異なるグループを
最大N件収集し、探索後に実コンパイルで確認する。確認コンパイラはVC++でも使えるが、
初回解析にはClangが必要。`--checker compiler`では簡易判定がないため利用できない。

Windowsでは **x64 Native Tools Command Prompt** で、リポジトリのルートから実行する。
`jumbo.json` は自分のプロジェクトの設定ファイルへ置き換え、解析側とVC++側で
インクルード・マクロ・言語規格などを揃える。

まず最大20件を確認する例:

```bat
python -m jumbo_helper --config jumbo.json --checker indexed --optimize --jobs 8 --analysis-jobs 8 --search-seconds 60 --iterations 1000000 --audit-rejections 20 --audit-log out\rejection-audit.jsonl --log-file out\run.log --result-file out\result.json
```

**多めに収集する例（最大500件）:**

```bat
python -m jumbo_helper --config jumbo.json --checker indexed --optimize --jobs 8 --analysis-jobs 8 --search-seconds 300 --iterations 10000000 --seed 1 --profile-cache out\profiles --audit-rejections 500 --audit-log out\rejection-audit.jsonl --log-file out\run.log --result-file out\result-seed1.json
```

`clang++`がPATHにない場合は、実際のインストール先に合わせて次を追加する:

```text
--analyzer-executable "C:\Program Files\Microsoft Visual Studio\2022\Community\VC\Tools\Llvm\bin\clang++.exe"
```

- 採取するのは**最初の異なるNグループ**。同じファイル・同じ順序は同一実行内で重複除外する。
  全件調査やランダム抽出ではなく、N件未満で終わる場合もある。
- 診断用コンパイルは通常の「ベスト更新候補だけを確認する」ルールの例外。
  **診断用に最大N回追加**され、`--jobs 8`なら最大8並列。
  探索時間の上限には、この追加検証時間を含まない。件数を増やすと時間とログ容量も増える。
- 多様なケースを集めたい場合は `--seed 2` などに変更し、結果JSONの保存先も変える。
  JSONLログは追記されるが、異なる実行間では重複除外しない。
- この機能は診断・改善データの収集用。最終分割や簡易判定ルールを自動変更しない。

終了時の `SUMMARY audit` と結果JSONの `rejection_audit` で件数を確認する。
JSONLの `checked` レコードの分類は次の通り:

|`classification`|意味|
|---|---|
|`false_rejection`|簡易判定は拒否したが実コンパイルは成功した（誤棄却）|
|`confirmed_rejection`|実コンパイルも失敗した|
|`inconclusive`|タイムアウト・起動エラーなどで確認できなかった|

採取直後の `sampled` レコードは `not_checked`。`run_id` と `case_id` で検証後の
`checked` と対応付ける。途中終了した場合、採取記録だけが残ることもある。
ログにはファイル一覧と順序、判定理由、コンパイル設定・診断、元.cpp本文と
依存ファイルのハッシュが入る。依存ヘッダー本文やSDK自体は保存しない。

PowerShellで誤棄却だけを取り出す例:

```powershell
Get-Content out\rejection-audit.jsonl -Encoding UTF8 | ForEach-Object { $_ | ConvertFrom-Json } | Where-Object { $_.event -eq 'checked' -and $_.classification -eq 'false_rejection' } | ConvertTo-Json -Depth 30 | Set-Content out\false-rejections.json -Encoding UTF8
```

0件なら、その実行で誤棄却を確認できなかったという意味で、存在しない保証ではない。
採取自体が0件の場合は、`fast_rejected`、近傍回数、探索の終了理由も確認する。
詳細は [使用ガイド](USAGE.md) を参照。

## 検証結果

- [Bullet 97ファイル・8並列](reports/bullet-async.html): 97→1グループ、最終再コンパイル成功。初回解析は約90秒。元の順序で1グループの成功解が既知の規模試験だが、探索中には順序依存の衝突も発生した。
- [Bulletの見逃し修正](tests/BULLET_FALSE_PASS_FIX.md): 保存した5件を実コンパイルで再現し、判定規則の修正後は5件とも検出できた。
- [Ninjaの衝突を含む8ソース](reports/ninja-anneal.html): 3seedとも8→2グループ、最終再コンパイル成功。
- [簡易判定の回帰評価](tests/CHECKER_REGRESSION_RESULTS.md): 人工268ケースは一致244、見逃し24、誤った失敗予測0。OCCTの保存済み失敗375件を全件検出し、成功32グループも全件一致。すべて実コンパイルで再確認した。成功32件の平均は簡易判定70ms、実コンパイル5.21秒（8並列の各ジョブ時間）。
- Godot 4.4 のLinuxエディタ構成で1,957本のC++入力を118本に集約し、8並列のクリーンコンパイルは15分11秒から3分00秒になった。[実測レポート](reports/godot-4.4.md)
- [OCCT大規模実験](reports/occt-anneal.html): 339→7、1,186→25グループ。既存ターゲットの全ソースを使い、全出力グループの独立再コンパイルに成功。初回解析とキャッシュ再利用の時間はレポートに分けて記載。[再現手順](tests/OCCT_REPRODUCTION.md)。

実験スクリプトは通常のオブジェクト生成で確認する。最終分割を別途再コンパイルし、未確認の分割を成功結果として報告しない。

## 制約

簡易判定は近似であり、成功・失敗の両方向に誤判定がありうる。複雑なプリプロセッサ状態、ガードの解除、テンプレート、完全な名前探索には対応していない。実コンパイルによるベスト候補の確認が必要。

焼きなましは最小グループ数を保証しない。コンパイル成功も、リンク成功・実行時の意味の保持・ビルド時間短縮を保証しない。グループを減らすと実際のビルド並列度も下がるため、本ツールの目的値と総ビルド時間の最適化は区別する。

初回解析には時間とメモリがかかる。初回コスト、探索中の判定時間、確認コンパイル時間、キャッシュ再利用数を分けて評価する。

旧保守モードは `--conservative`、追加のClang構文検査を使うモードは `--hybrid`。`--compare` はグループごとに逐次実コンパイルして比較する。[設計・過去の実験](DESIGN_HISTORY.md)も参照。

## 開発と配布

[開発手順](CONTRIBUTING.md)・[リリース準備](RELEASE.md)。

```sh
python3 -m unittest discover -s tests -p 'test_*.py'
python3 -m pip wheel --no-build-isolation --no-deps . -w out/dist
```

実装は [MIT License](LICENSE)。有償配布・商用利用に使える一方、受領者にも改変・再配布の権利を認める。[MITの原文](https://opensource.org/license/mit)を参照。第三者コードの実験用スナップショットは各プロジェクトのライセンスを維持する（[一覧](THIRD_PARTY_NOTICES.md)）。


### 警告を含む検証条件

MSVC・Clangプリセットはマクロ再定義を既定でエラー化する
（/we4005・-Werror=macro-redefined）。解除は --macro-redefinition default。
全警告をエラー化するには --warnings-as-errors を指定する（MSVC: /WX、Clang/GCC: -Werror）。
独自argvは警告フラグを明示する。VSプロジェクトと警告設定も揃えること。
通常の最適化での `verified=True` は、指定したライブラリを作成し、利用側がそれを実際にリンクできたことを含む。`--compile-only` の検証範囲は各グループのコンパイルまで。
詳細は [警告と検証の範囲](USAGE.md#警告と検証の範囲) を参照。

### 静的ライブラリと利用側ターゲットのリンク検証

たとえば `Editor.exe` が `Core.lib` をリンクする場合、設定JSONの `final_build.project` に `Core.vcxproj`、
`final_build.consumer` に `Editor.vcxproj` を指定する。VS2022の開発者環境で通常の `--optimize` を実行すると、
探索後にこの順で再ビルドする。ログの `final build: consumer` は、指定したエディタ側のビルドを表す。
`--standalone` で特定の元.cppを単独に固定できる。既定の修復は最初にリンクできた案で終了する。
split から簡易リンク検査・分割修復・出力まで一度に行うには、最適化コマンドに `--repair-link-risk` を追加する。
保存済みの分割を再ビルドする前に、`python -m jumbo_helper.link_risk out/result.json` で外部変数・自由関数の重複候補をソースから調べられる。
`--repair-dir out/jumbo-repaired` を付けると宣言と定義を分ける分割を試し、簡易検査を通った候補を別ディレクトリに出力する。
設定と実行例は [実プロジェクトで最終検証](USAGE.md#実プロジェクトで最終検証) を参照。
