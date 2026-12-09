# 使い方と既存ビルド設定

## 通常のコマンドと既定値

VC++ 開発者コマンドプロンプトで、設定ファイルのあるディレクトリから実行します。

```bat
jumbo-build-helper
```

| 項目 | 通常の既定値 | 変更例 |
|---|---|---|
| 設定ファイル | カレントディレクトリの `jumbo_config.json` | `jumbo-build-helper my_project.json` |
| 分割と検証 | 設定のコンパイラで `split`。再開時は保存した分割を再確認 | `--resume out/first/result.json` |
| 並列数 | 8 | `--jobs 16` |
| 焼きなまし | オフ | `--anneal on` |
| 最終検証 | 静的ライブラリと利用側を実リンク。多重定義があれば高速修復 | `--compile-only` で各グループのコンパイルまで |
| 出力 | 実行ごとに `out/run-日時-PID/` を新規作成 | `--run-dir out/first` |

実行フォルダに `result.json` と `run.log`、検証成功時には `jumbo/` に .cpp と `manifest.json` を保存します。名前を指定した実行フォルダには新しいパスを使います。`jumbo-build-helper --print-config` で実行前に設定・予定工程・出力先を確認できます。自動生成されるフォルダ名は起動ごとに変わります。

実リンクには設定JSONの `final_build.project`（静的ライブラリの `.vcxproj`）と `final_build.consumer`（それを直接リンクする EXE/DLL の `.vcxproj`）が必要です。設定不足は解析・コンパイル前に表示します。[VC++ 設定例](examples/msvc.json)

普段使う指定は `--help`、全引数は `--help-all` に表示されます。従来の `--config FILE` 形式は以前と同じ動作です。この形式では設定内のグループを検査し、`--optimize` を追加すると `indexed`・`single`・焼きなましオンで探索します。

## ２つの実行モード

|チェッカー|初回解析|確認コンパイラ|Clangのインストール|
|---|---|---|---|
|`--checker compiler`（通常コマンドの既定）|Clang 解析を省略し実コンパイルで確認|GCC / VC++ / Clang / カスタムコマンド|不要|
|`--checker indexed`（従来の `--config FILE` の既定）|Clangで解析し、メモリ上の簡易判定を使用|GCC / VC++ / Clang / カスタムコマンド|必要|

どちらも焼きなましの評価値はグループ数のみ。確認済みベストを更新しうる候補を
実コンパイルし、確認済みの分割だけを返す。初期の単独確認は別途行う。
`compiler` モードは不正候補を事前に除外できないため、確認コンパイルが増えやすい。
このモードのコンパイル失敗は簡易判定の誤判定としては数えない。
`compiler_failed_groups` と `checks` に実コンパイル結果を残す。

## GCCのみで使う

Python 3.10以降とGCCのC++ドライバー `g++` が必要。
リポジトリのルートで実行する例:

```sh
python3 -m jumbo_helper examples/gcc.json --compile-only
```

実行ファイル名が `g++-13` なら `--compiler-executable g++-13` を付ける。
簡易判定も使う場合はClangを用意して `--checker indexed --analysis-jobs 8` に変更する。
GCC専用の拡張などをClangが解析できない場合は `compiler` モードを使う。
GCCとClangのプリプロセッサ条件や言語拡張は完全には同一ではない。

## VC++のみで使う

WindowsでVisual Studioの **x64 Native Tools Command Prompt** を開き、Windows版の
Pythonで実行する。対象がx86/ARM64なら、そのターゲット用の開発者環境を選ぶ。
`cl.exe`、Windows SDK、`INCLUDE` などはその環境から引き継ぐ。

```bat
python -m jumbo_helper examples/msvc.json
```

Pythonのランチャーを使う環境なら `python` を `py -3` に置き換える。
MSVCプリセットは `/c /TP` と、ジョブごとに異なる `/Fo`・`/Fd` を生成する。
オブジェクト・コンパイラPDBの出力先を8ジョブで共有しない。
独自argvでも、cl.exe / clang-clを検出した場合は末尾の /Fd をジョブ専用パスにする。
応答ファイルや _CL_ 環境変数の共有PDB指定も上書きする。内部のコンパイラが見えない
独自ラッパーやMSBuildでは、自分で /Fd{pdb} と出力先の分離を設定する。
ソースの文字コードはプロジェクトに合わせる。例ではUTF-8を明示している。

簡易判定を使う場合はWindows版の `clang++` を用意し、例えば:

```bat
python -m jumbo_helper --config examples/msvc.json --checker indexed --optimize --jobs 8 --analysis-jobs 8 --profile-cache out\profiles-msvc --output-dir out\msvc-indexed --result-file out\msvc-indexed.json
```

`clang++` がPATHにない場合は `--analyzer-executable "C:\path\to\clang++.exe"` を付ける。
解析側はGCC形式のClangドライバー引数を使う。`cl.exe` や `clang-cl` を解析コマンドに
そのまま置き換える方式には対応しない。MSVC拡張のうちClangが解釈できないコードは
`compiler` モードで使う。WSLのPythonからWindowsの `cl.exe` へ渡すパスや環境の
自動変換は実装していないので、VC++にはWindows版Pythonを使う。

## 警告と検証の範囲

通常の最適化で `verified=true` になるには、選んだ分割で指定のライブラリを作成し、そのライブラリを指定の EXE/DLL が実際にリンクする必要がある。`--compile-only` では、指定のコンパイラ・引数で全グループがコンパイルできたことを表す。実行時の挙動は利用側のテストで確認する。元プロジェクトの警告レベル、警告の抑制・
エラー化、マクロ定義、インクルードパス、PCH、構成・プラットフォームも揃える。
VSで /WX を使っているなら、本ツールにも必ず同じ設定を渡す。

プリセットの既定ではMSVCに /we4005、Clangに -Werror=macro-redefined を追加し、
マクロ再定義をエラーとして扱う。GCCにはこのClang用オプションを追加しない。
GCCでマクロ再定義警告もエラー化したい場合は --warnings-as-errors を指定する。
独自argv配列は変更しないため、/we4005・/WX・-Werrorなどを自分で指定する。

~~~bat
python -m jumbo_helper --config jumbo.json --checker compiler --optimize --initializer split --jobs 8 --warnings-as-errors
~~~

|指定|動作|
|---|---|
|--warnings-as-errors|プリセットで全ての有効な警告をエラー化（MSVC: /WX、Clang/GCC: -Werror）|
|--no-warnings-as-errors|設定ファイルによる上記自動追加を解除|
|--macro-redefinition error|MSVC/Clangのマクロ再定義をエラー化（両プリセットの既定）|
|--macro-redefinition default|マクロ再定義のエラー化フラグを自動追加しない|

JSONでは compiler プリセット内に "warnings_as_errors": true と
"macro_redefinition": "error" または "default" を指定できる。CLI指定を優先する。
解除指定はユーザーが flags に直接書いた /WX・/we4005・-Werror 等を除去しない。
GCCのmacro-only error指定と、独自argvへの自動エラー化指定は設定エラーになる。
全警告のエラー化は既存の無関係な警告でも単独確認を失敗させるため、既定では無効。

自動追加フラグはプリセットの flags と --compiler-arg の後ろに配置する。
ただし、ソースのpragma、応答ファイルや環境変数による指定なども診断に影響する。
抑制済みの警告まで必ず検出できる保証ではない。ログのコンパイラ診断も確認する。
結果JSONの configuration.warning_policy、--print-config、ログの WARNING POLICY に
選択したポリシーと追加フラグを記録する。独自argvは management=external と表示し、
内部で指定された警告フラグを解析した結果とは区別する。

警告文字列の単純検索は行わず、コンパイラの終了コードで判断する。
マクロ漏洩で後続.cppの #ifdef が変わっても再定義が発生しなければ警告は出ないため、
本設定だけで全てのUnity/Jumbo由来の動作変更を検出できるわけではない。
コンパイラ設定を変えた後は再検証する。--resumeでも前回グループを現在の設定で再確認する。

## 同じジャンボで失敗した組合せを調べる

~~~bat
py -m jumbo_helper --config jumbo.json --checker compiler --optimize --initializer split --anneal off --jobs 8 --explain-conflicts --result-file out/result.json --output-dir out/fixed
~~~

出力先には新規ディレクトリを指定する。split は失敗範囲を二分し、コンパイルを通った最終分割を出力する。
元のファイルを修正する手掛かりは結果JSONの conflicts に保存する。sources は失敗時の取り込み順、
singleton_status は同じ順の単独検証結果（unchecked は未確認）、final_group_indices は best_groups の
0始まりの添字（検証済み分割がない場合は null）。診断で入力.cppの位置を読み取れた場合は
locations に該当行のコードと診断を記録する。ヘッダーや位置を解析できない診断も
checks[check_index].diagnostics に原文が残る。コードを含むため結果JSONは社内で取り扱う。
追加コンパイルは行わない。全ての単独結果も必要なら --initial-check on を指定する。
複数ファイルの失敗は、その並びで失敗したという意味であり、全ペアが衝突したという意味ではない。

## 自分のプロジェクトの設定

以下の例のソース一覧・フラグは自分のプロジェクトに合わせて変更する。

プロジェクトのルートに、例えば `jumbo.json` を作る:

```json
{
  "working_directory": ".",
  "sources": ["src/a.cpp", "src/b.cpp", "src/c.cpp"],
  "analyzer": ["clang++", "-std=c++20", "-Iinclude", "-DNDEBUG"],
  "compiler": {
    "kind": "gcc",
    "executable": "g++",
    "flags": ["-std=c++20", "-O2", "-Iinclude", "-DNDEBUG"]
  },
  "timeout_seconds": 120
}
```

上の GCC 設定で使う最適化コマンドには `--compile-only` を指定する。VC++ の通常の最適化では `compiler` を以下に置き換え、`final_build` を同じ階層に追加する。`compiler` モードでは `analyzer` は省略できる。
`indexed` モードでは解析側にも同じインクルード・マクロ・言語規格・ターゲットを指定する。

```json
{
  "compiler": {
    "kind": "msvc",
    "executable": "cl.exe",
    "flags": ["/std:c++20", "/EHsc", "/MD", "/O2", "/Iinclude", "/DNDEBUG", "/utf-8"]
  },
  "final_build": {
    "project": "Core/Core.vcxproj",
    "consumer": "Editor/Editor.vcxproj",
    "configuration": "Release",
    "platform": "x64"
  }
}
```

`flags` は全ソースに共通するコンパイルオプションだけにする。元の.cpp名や、
共有される出力先を混ぜない。追加の `/Fa`、`/Fp`、`/ifcOutput` などを使うなら、
その出力先の共有が問題にならないかもプロジェクト側で管理する。
引数は配列の１要素ごとにそのまま渡す。空白を含むパスも１要素にする。
`@flags.rsp` のようなレスポンスファイルも利用できるが、内容はコンパイラが処理し、
本ツールはMSBuild変数の展開や引数形式の変換をしない。

- `sources` と設定内の `working_directory` は設定ファイルのディレクトリ基準。
- `working_directory` を省略した場合は呼び出し元の作業ディレクトリを維持する。
- コンパイラ引数内の相対パスは、その作業ディレクトリ基準。
- CLIの `--output-dir`、`--result-file`、`--profile-cache` などは呼び出し元基準。
- `sources` は明示的な一覧。glob、`.vcxproj`、`compile_commands.json` の自動読込は未対応。
- `groups` を指定すると `--compare` などで検査する順序付きグループを指定できる。
  最適化は `sources` 全体を対象に、通常は単独グループ、`--resume`時は前回ベストから始める。

まず実際の設定を確認する:

```sh
python -m jumbo_helper jumbo.json --print-config
```

解析・ビルドを起動せず、解決したソース・プロジェクトの絶対パス、構成、作業ディレクトリ、実行コマンド、予定工程 `steps` を表示する。コンパイルだけの設定を確認する場合は実行時と同じ `--compile-only` を加える。

## コマンドライン引数

### 前回のベストから再開

前回 `--result-file` で保存した結果JSONを `--resume` に指定する:

```bat
python -m jumbo_helper --config jumbo.json --checker compiler --optimize --resume out\result-1.json --result-file out\result-2.json --jobs 8 --search-seconds 120 --seed 1
```

例えば100ソースを前回7グループにまとめた場合、7グループから再開する。
現在の設定でその7グループを再コンパイルし、成功した場合に探索を始める。
元の100ソースの単独確認は行わない。再確認で失敗した場合は対象・診断をログに残して中断し、
古い成功結果をそのまま信用したり、黙って単独グループへ戻したりはしない。

- 入力は `verified=true` の結果JSON、または出力した `manifest.json`。実リンク修復時は、確認コンパイル後に最終ビルドで失敗した結果JSONや、修復候補として出力した未検証の manifest からも再確認できる。
- 設定のソース集合と完全一致する必要がある。追加・削除・パス移動、重複・欠落はエラー。
- グループ内のファイル順序を保持する。前回結果と出力結果は別ファイルにする。
- コンパイラ・引数・温度・探索時間・近傍回数は今回の指定を使用する。
- 乱数状態、途中の現在解、過去の試行履歴・コンパイルキャッシュは引き継がない。
  前回ベストを初期解にして、開始温度から新しく焼きなます。別の探索にはseedも変更できる。
- 索引モードでは `--profile-cache` を併用できる。`--resume`だけでは初回解析を省略しない。
- 開始・終了ログの初期グループ数と削減率は、今回の再開地点を基準にする。

### 貪欲法で初期解を作る

他の初期解生成方法は下の「指数探索＋二分探索」「失敗範囲の再帰分割」を参照。

`--optimize --initializer greedy` で連続統合の貪欲法を選ぶ。
最初に各単独グループを実コンパイルで確認し、設定の `sources` 順に処理する。
現在のグループに次のソースを追加し、失敗した時点でその手前までを確定する。
失敗した追加ソースから新しいグループを始め、以前のグループには戻らない。
例えばABが失敗したらAを確定し、Bを起点として次にBCを試す。
グループ数だけを評価し、成功確認した統合だけを確定する。

- `--anneal off`: 貪欲法の結果をそのまま出力。焼きなましの近傍試行は0回。
- `--anneal on` で貪欲法の結果から焼きなましを開始する。`--config FILE --optimize` 形式ではこれが既定。
- `--initializer single` で初期分割を維持する。再開時と `--config FILE --optimize` 形式ではこれが既定。

確認コンパイルは `--jobs` 並列。現在のグループが1つでも、AB・ABC・ABCDのような
連続した追加候補を最大jobs件先行確認する。結果を前から順に、確認でき次第適用し、
最初の失敗で区切り、それより長い先行候補の結果は統合に使わない。
例えばABが失敗、ABCが成功でも、ABCは採用せずAを確定してBCを試す。
失敗が判明する前に開始したコンパイルは完了させる。失敗を知った後にそのグループを
さらに伸ばして新しいコンパイルを開始することはない。
簡易判定で追加不可と分かった場合もそこで先行候補の生成を止める。
残り候補が少ない場合はjobs未満になる。先行確認は無駄になる場合があり、逐次より
回数が増える。同じ判定結果なら逐次と並列の分割は同じになる。

貪欲法の進捗は `files=処理済みソース数/全ソース数 groups=作成済みグループ数`。
グループ数には現在伸ばしているグループも含め、未処理分は含めない。
`run`は「現在実行中のコンパイル数/指定した最大並列数」（例: `run=3/8`）、最後の `peak_parallel` は貪欲法だけの実測最大並列数。
`--resume`時もファイル進捗は元.cpp数で数え、グループ項目数とは区別する。

`indexed`モードは簡易判定に通った統合案だけをコンパイルし、誤棄却診断も併用可能。
`compiler`モードは簡易判定を介さず確認する。
初期確認・貪欲法・焼きなましで確認結果を共有する。コンパイル回数に上限はなく、初期解生成は最後まで処理する。
`--search-seconds`・`--iterations`・温度は焼きなましだけに適用される。

`--resume`と併用した場合は前回の各グループを1項目として再確認し、グループ単位で
先頭から統合する。貪欲法内ではそのグループを分割せず、各グループ内の順序を保つ。
焼きなましを続ける場合は、その後に通常の分割・移動も行う。
結果JSONの `greedy` に統合試行・成功・簡易拒否・コンパイル数・終了理由、
`greedy_seconds`に経過時間、`anneal_initial_group_count`に貪欲法後のグループ数を保存する。
`SUMMARY`にも表示し、焼きなましの近傍統計とは区別する。

### 指数探索＋二分探索（bisect）

`--initializer bisect`は先頭から、2・4・8…項目をまとめた終端候補を試す。
最大`--jobs`件を同時に確認し、実際に成功した最長候補を残す。その先の失敗候補との
間を、1並列なら二分探索、複数並列なら最大jobs個の内点で絞り込む。
得られた成功グループを確定し、その次の項目から同じ処理を繰り返す。

C++の成否は厳密には単調でないので、失敗地点より先の成功を見逃す可能性がある。
**最初の失敗境界や最大の成功範囲を必ず求める方式ではない**。
成功と推測した未検証グループを採用することはなく、出力の全グループは確認済み。
既存の`greedy`と異なる分割になる場合がある。

### 失敗範囲の再帰分割（split）

`--initializer split`は最初に初期項目数と`--jobs`の小さい方の数へ、順序を保ってほぼ均等に分割する。各範囲を並列確認し、成功した範囲は確定する。
失敗した範囲だけ中央で二分して再確認する。幅優先で最大jobs範囲を並列処理するため、
例えば100ファイル・8並列なら12～13ファイルずつの8範囲から開始する。
1並列なら従来通り全体から開始する。再開時は前回グループを分割せず項目として扱う。

分割完了後は、重ならない隣接ペアの統合を並列確認する。偶数・奇数位置の境界を交互に試し、
統合があれば繰り返す。単調性は仮定せず、統合するペアも必ず実コンパイルで確認する。
確認は最大jobs件を実行し、空いた枠に次のペアを投入する。統合は各巡回の確認終了後に
元の順序で適用するため、コンパイルの完了順によって分割結果は変わらない。
cleanupの表示は、r=周回.巡回（1/2）、pairs=確認済み/その巡回の全ペア、
merged=cleanupでの累計統合数、g=適用済みのグループ数（ログではgroups）を表す。
成功確認済みでまだ適用前の統合もmergedに含む。バーは現在の巡回の進捗で、
処理全体の残り時間ではない。次の巡回ではリセットされる。
cleanupは初期解生成の一部で、探索時間制限の対象外。統合がなくなるまで続ける。
境界をずらして再配置するわけではないため、大域的な最少グループ数の保証はない。
必要ならその後に焼きなましを実行する。

### 新しい初期解生成方式に共通する設定

```bat
python -m jumbo_helper --config jumbo.json --checker compiler --optimize --initializer split --anneal off --jobs 8 --result-file out\split.json
```

`split`を`bisect`に替えて比較できる。`--anneal on`なら確認結果を引き継いで焼きなましを続ける。
初期グループの事前確認は `--initial-check auto|on|off` で選択する。
既定のautoは、`--checker compiler --initializer split`かつ`--resume`なしの場合だけ省略する。
この組み合わせでは、単独確認を挟まず、最初の並列範囲を実コンパイルする。
`on`は従来の全初期グループ確認を行う。`off`は省略を明示する指定で、同じ条件でのみ利用できる。
その他の初期解生成方法・索引モード・再開時は、autoでは事前確認を行う。
`--resume`時は前回グループを分割の最小単位とし、グループ内の順序は保つ。
コンパイル回数に上限はない。旧コマンドから `--max-compiles N` を削除する。Python APIの `max_compiles` 引数も廃止した。
事前確認を省略した場合は未確認の範囲を成功扱いしない。単独ファイルの失敗で
全体の分割を検証できなければ、結果JSONを保存して終了コード2を返す。
`verified=false`、`best_group_count=null`、`best_groups=[]`となり、
`partial_groups`（成功済み）、`unverified_groups`（未確認）、`failed_groups`（失敗）を別に保存する。
失敗診断は`checks`とログに残る。焼きなましは実行せず、`--output-dir`にも出力しない。
この未完了JSONは`--resume`には指定できない。失敗原因を直して再実行する。
単独ファイルまで分割して失敗した場合は`initialization_source_failed`が終了理由になる。
タイムアウト・起動エラーはC++のコンパイル失敗とは区別して中断する。

`indexed`モードでは簡易判定を通った候補だけ実コンパイルするので、誤棄却の影響を受ける。
`--audit-rejections`は両方式でも利用できる。純粋に実コンパイルで比較するなら`--checker compiler`を使う。

進捗の`files`は確定済み範囲に含まれるソース数、`groups`はその確定済みグループ数。
`split`では先頭以外の範囲も先に確定する。隣接統合中は残作業量が未定なので活動表示へ切り替える。
結果JSONの`initialization`に方式ごとの統合・棄却・コンパイル回数・終了理由、
`initialization_seconds`に時間を記録する。`greedy` / `greedy_seconds`は旧互換として貪欲法時だけ残す。
`--search-seconds`と`--iterations`は焼きなまし専用で、初期解生成の時間制限ではない。

### 進捗と結果

ログ冒頭の `PLAN` と画面左端の `[step 現在/全体]` で実行順を確認できます。通常コマンドの初回実行は次の8工程です。

| 工程 | 内容 |
|---|---|
| 1–4 | 設定読込、対象構成の VC++ 入力確認、split による分割、隣接グループの統合確認 |
| 5/8 | `Building library and consumer`。ライブラリを作成し、指定した EXE/DLL を実リンク |
| 6/8 | `Repairing duplicate link symbols`。多重定義の定義元を探して分割し、再ビルド。最初のリンクが通れば `SKIPPED` |
| 7–8 | 確認済みジャンボの出力、結果JSONの書き出し |

修復中の再試行は同じ工程番号で `attempt` が進みます。`--resume`、焼きなまし、簡易リンク検査、出力先などの指定に応じて工程数は変わります。`--compile-only` の計画には実リンクとその修復工程は含まれません。

詳細ログは実行フォルダの `run.log` に UTF-8 で逐次追記する。従来の `--config FILE` 形式で実行フォルダを指定しない場合は `out/run.log`。
通常のコンソールでは `--console auto`（既定）により、実行中の表示を1行更新にする。
処理段階、現在解／確認済みベスト、実行中・完了・失敗コンパイル数、近傍回数を表示し、
正常時は画面をスクロールさせない。コンパイル失敗・タイムアウト・解析失敗では、
対象ファイルと診断全文を画面にも表示してから進捗表示に戻る。終了時は要約を表示する。
探索候補の衝突による失敗も表示対象。ログファイルには成功時の診断も含め全文を保存する。
WindowsでもANSI制御に依存せず、キャリッジリターンによる行更新を使用する。

バーは処理段階ごとに切り替わる。解析は処理済みソース数（キャッシュ再利用を含む）、
初期確認は終了したグループ数、探索は時間／近傍回数の予算消費率を示す。
探索の割合は最適解への近さでも、全処理の完了率でもない。途中終了する場合もある。
索引作成・最後の候補確認は残作業量が確定しないので、動くマーカーと `--%` を表示する。
コンソールのバー・経過秒は約0.2秒ごとに更新し、ログの定期記録間隔とは独立している。

### ゆっくり動く表示確認デモ

小さいサンプルは `--search-seconds` を増やしても早く終わる場合がある。
次の専用デモは48ソースを生成し、**各実コンパイルの前に3秒待つ**。
8並列でも初期確認だけで約18秒以上かかり、表示を確認できる。
待ち時間はこのデモのラッパーに限定され、通常のツールには入らない。

Visual Studioのx64 Native Tools Command Promptで、リポジトリのルートから:

```bat
python examples\progress_demo.py --compiler msvc
```

エラー表示も確認する場合:

```bat
python examples\progress_demo.py --compiler msvc --collision
```

`--delay 5` でさらにゆっくりにできる。GCCなら `--compiler gcc`、必要なら
`--compiler-executable g++-13` を付ける。ログ・結果・生成サンプルは実行ごとに
`out/progress-demo/` 以下へ保存し、冒頭にパスを表示する。
コンパイル自体は実コンパイラで行うが、人工的な待ち時間を含むので性能測定には使わない。

### ログと統計

### 「合体できるのに拒否された」ケースの収集

索引判定が過剰に拒否しているか調べる場合は、通常の探索に以下を追加する:

```text
--checker indexed --audit-rejections 20 --audit-log out\rejection-audit.jsonl
```

この診断は、探索で簡易判定に拒否された**最初の異なる20グループまで**を収集し、
探索終了後に設定済みコンパイラ（VC++でも可）で確認する。並列数は `--jobs` に従う。
同じファイル・同じ並び順の重複は除外する。全ケースの網羅や無作為抽出ではない。

- `false_rejection`: 簡易判定は拒否したが、実コンパイルは成功した。
- `confirmed_rejection`: 実コンパイルも失敗した。
- `inconclusive`: タイムアウトやコンパイラ起動エラーなどで判定できなかった。
- `not_checked`: 採取したがまだコンパイルしていない。途中終了時にも採取記録は残る。

JSONLへ採取時の `sampled` と検証後の `checked` を追記する。
`run_id`・`case_id` で対応付けでき、対象と順序、簡易判定理由、コンパイラ／解析引数、
作業ディレクトリ、実コンパイル結果・診断、元.cpp本文、依存ファイルのハッシュを保存する。
依存ヘッダー本文・SDK・ライブラリそのものは保存しないので、再現には同じ環境が必要。
誤棄却が確認された場合は通常のコンソールにも通知し、最後に件数とログの場所を表示する。

**既定は無効。診断用コンパイルはベスト更新時のみという通常ルールの例外で、
診断用に最大N回追加される。** 結果JSONの `rejection_audit` と
最終ログに別集計し、通常探索のコンパイル回数・最終分割は変更しない。
自動的に判定ルールを学習・変更する機能ではなく、改善・回帰テスト用の記録である。
`--checker compiler`では簡易判定がないので指定できない。

収集が0件なら、その探索では簡易判定による拒否を採取できていない。
近傍数・探索時間の上限や終了理由も確認する。

### ログと統計の詳細

`--console scroll` なら従来通り詳細ログを標準エラー出力へ表示する。
リダイレクトや非対話環境では `auto` / `live` とも通常の行単位ログに切り替え、
画面更新用の文字を混ぜない。画面が狭い場合はステータス末尾を省略する。
通常コマンドは結果JSONを実行フォルダに保存する。従来の `--config FILE` 形式では `--result-file` で保存先を指定できる。
成功・失敗の両方についてコンパイル対象一覧、所要時間、コンパイラの出力を残す。
初期確認が失敗して結果JSONを生成できない場合も、ログは残る。
ジャンボの失敗では組み合わせに含まれる全ソースを表示する。原因箇所はコンパイラの
診断で確認する（単一の原因ファイルをツールが断定するものではない）。

処理が長い間は10秒ごとに工程名と実行中のコンパイルを表示する。
コンパイラ診断は各プロセスの終了時に記録し、タイムアウト時は取得済みの出力を残す。
`--log-file logs/run.log --progress-interval 5` で保存先と表示間隔を変更できる。
ログのパスは呼び出し元基準。`--print-config` は実行フォルダ・ログを作成せず設定を表示する。

最適化の開始時にはソース数・初期グループ数と焼きなまし設定を表示する。
通常は1ソース1グループ、再開時は前回ベストのグループ数になる。
探索中の進捗行 には、現在解のグループ数（未確認を含む）、確認済みベスト、
近傍試行回数・採用回数・温度も表示する。探索情報は最大約1秒間隔で更新し、
表示は `--progress-interval` の間隔に従う。

終了時の `SUMMARY` には以下をまとめる:

- 初期→最終の確認済みグループ数と削減率、終了理由。
- seed、試行・時間上限、開始／終了温度、指数冷却、コンパイルのタイムアウト・並列数。
- 近傍試行・採用・棄却・変化なしの回数、操作別試行数。操作選択は各20%。
- 初期／候補別コンパイル回数、成功／失敗数、実測最大並列数。
- 解析・索引作成・初期確認・探索・終了後の確認待ち・実行全体の経過時間。

近傍試行回数には、操作不能や状態が変わらなかった試行も含む。
現在解が改善した回数と確認済みベスト更新回数は別。最後に採用するのは確認済みベスト。
累積コンパイル時間は並列ジョブの時間の合計なので、実際の待ち時間とは異なる。
累積解析時間には再利用したキャッシュに記録された過去の解析時間も含む。
`run_seconds` は起動後の設定読込から生成ファイルの出力完了まで（結果JSON・要約出力前）。
従来のJSONの `total_seconds` は初期確認＋探索＋確認待ちで、事前解析は含まない。

|引数|内容・既定値|
|---|---|
|`CONFIG`|通常の最適化に使う設定JSON。省略時 `jumbo_config.json`|
|`--run-dir DIR`|生成物・結果・ログをまとめる新しいフォルダ。通常は `out/run-日時-PID/`|
|`--config FILE`|設定したグループを検査する従来形式。最適化は `--optimize` を追加|
|`--optimize`|分割を探索し、最後にライブラリと利用側を実リンク。多重定義は既定で高速修復|
|`--compile-only`|グループのコンパイルまで確認する。MSBuild・`final_build` 設定不要。`--repair-link-risk` の簡易検査は併用可|
|`--final-build`|分割の最終ビルドだけを検証する。自動修復は省略|
|`--repair-link-fast`|通常の最適化と同じ高速修復を明示。探索後の最終分割を実リンクする|
|`--repair-link`|より広く修復案を探索する。焼きなまし中のベスト候補も実リンク|
|`--initializer single\|greedy\|bisect\|split`|初期解の作り方。通常の初回は split、再開および従来形式は single|
|`--anneal on\|off`|初期解作成後に焼きなましを行うか。通常は off、従来形式は on|
|`--initial-check auto\|on\|off`|初期グループの事前確認。autoはcompilerモードのsplit（再開なし）のみ省略|
|`--checker indexed\|compiler`|通常は compiler、従来形式は indexed|
|`--compiler clang\|gcc\|msvc`|プリセットの選択。異なるコンパイラの既存flagsを自動変換しない|
|`--compiler-executable PATH`|確認コンパイラの実行ファイルを上書き|
|`--compiler-arg=ARG`|確認引数を追加。複数回指定可。例 `--compiler-arg=-O0`|
|`--analyzer-executable PATH`|解析用clang++の実行ファイルを上書き|
|`--analyzer-arg=ARG`|解析引数を追加。複数回指定可。例 `--analyzer-arg=-Iinclude`|
|`--working-directory DIR`|コンパイラの作業ディレクトリを上書き|
|`--jobs N`|確認コンパイル並列数。8|
|`--analysis-jobs N`|Clang初回解析の並列数。1。compilerモードでは使用しない|
|`--profile-cache DIR`|Clang解析結果を保存・再利用。既定は保存しない|
|`--search-seconds S`|探索時間。30秒。初期確認・解析・終了後の確認待ちは含まない|
|`--iterations N`|近傍試行上限。20,000|
|`--timeout S`|解析・確認の各プロセスのタイムアウト。設定値を上書き。設定省略時60秒|
|`--seed N`|乱数seed。0。非同期完了順で結果は変わりうる|
|`--start-temperature T`|開始温度。1.442695|
|`--end-temperature T`|終了温度。0.02。指数冷却|
|`--failure-log FILE`|簡易成功・実コンパイル失敗の記録。実行フォルダの false-passes.jsonl（従来形式は out/ 内）|
|`--output-dir DIR`|確認済みジャンボ.cppとmanifest.jsonを生成。既定は実行フォルダの jumbo/。従来形式で実行フォルダを使わない場合は個別に指定|
|`--result-file FILE`|結果JSONの保存先。既定は実行フォルダの result.json。従来形式で実行フォルダを使わない場合は標準出力|
|`--resume FILE`|前回の結果JSONまたは manifest から単独指定と分割を復元する。最適化専用。初期グループは再コンパイル|
|`--link-log BUILD_LOG`|その分割のリンクログを `--resume` と共に読み、定義元を単独化して実リンクする。既定は `--repair-link-fast`|
|`--log-file FILE`|進捗・成功／失敗・診断全文をUTF-8で追記。実行フォルダの run.log（従来形式は out/ 内）|
|`--progress-interval S`|長時間処理中の稼働状況表示間隔。10秒|
|`--console auto\|live\|scroll`|既定auto。コンソールでは1行更新、非対話では通常ログ。scrollは常に詳細表示|
|`--audit-rejections N`|簡易判定で拒否した最大Nグループを探索後に追加コンパイル。既定0（無効）|
|`--audit-log FILE`|拒否ケース採取・検証結果のJSONL。実行フォルダの rejection-audit.jsonl（従来形式は out/ 内）|
|`--print-config`|解決済み設定だけを表示して終了|
|`--compare`|設定内のgroupsを簡易判定・実コンパイルで比較（逐次実行）。indexed の最適化と同時指定すると警告を表示し、比較を省略|
|`--fast`|互換用。indexed の既定の簡易判定と同じなので省略可能|
|`--conservative`|旧保守判定。unknownを返す場合がある|
|`--hybrid`|旧保守判定にClang構文確認を追加|

`compiler` モードは `--optimize` 用。`--compare`・旧判定モードとは併用しない。
プリセットではなく従来の `compiler: ["実行ファイル", "引数", ...]` 形式も利用できる。
カスタムargvに `--compiler` を指定して別形式へ自動変換することはしない。
CLIの追加引数はプリセットではflagsの後、必須の入出力指定の前に置く。
カスタムargvでは末尾へ追加する。

## .props / .vcxprojの設定は引き継がれるか

**最終ビルドでは MSBuild が対象の `.vcxproj` と `.props` を評価します。** 探索中のグループ確認は `cl.exe` を直接呼ぶため、設定JSONの `compiler.flags` に対象構成の評価済みの値を指定します。`$(ProjectDir)`、`$(Configuration)`、`%(AdditionalIncludeDirectories)` などは MSBuild 側で展開されます。

|既存設定|探索中のグループ確認での扱い|
|---|---|
|インクルード、マクロ、C++規格、最適化、ランタイム、例外、RTTI、強制インクルード|評価済みの値をflagsへ指定すれば再現可能。indexedでは解析側にも対応する設定が必要|
|Debug/Release、x86/x64、条件付き.props、継承順序|自動評価しない。構成・プラットフォームごとに設定ファイルを作る|
|ファイルごとの異なる/D・/I・言語設定等|自動統合しない。同じ条件のソース集合に分けて別々に実行する|
|PCHの/Yc・/Yu・/Fp、強制インクルード|元設定をそのまま使えるとは限らない。生成ジャンボがPCH条件を満たす必要があり、共有PCHの同時生成も避ける。PCH無効化での検証は元ビルドと同じ条件とは扱わない|
|コード生成、MIDL、カスタムビルド、ビルド前イベント、依存プロジェクト|自動実行しない。必要な生成物を先に準備し、探索中は入力を固定する|
|リンク、.lib、リソース、DLL配置、実行時動作|通常の最適化は探索後に .lib の作成と指定した EXE/DLL の実リンクまで検証する。配布や実行時の動作は利用側でテストする|
|C++モジュール・ヘッダーユニット|インクルード連結への自動変換に未対応|

既存プロジェクトで使う手順:

1. 対象Configuration/Platformで通常ビルドを成功させ、生成ヘッダー等を用意する。
2. VSのプロパティやMSBuildのログから、対象.cppの**評価後の実際のコンパイル引数**を確認する。
3. 共通条件の.cppを選び、`compiler.flags` と `final_build` のプロジェクト、構成、プラットフォームを設定する。
4. `--optimize --output-dir DIR` で探索・実リンク・必要な修復を行う。
5. 検証を通った分割を採用するには、対象構成で出力先の `candidate.targets` を静的ライブラリのプロジェクトに取り込み、利用側でテストを実行する。

## 外部ビルドラッパー

独自の検証スクリプトを `compiler` のargvに指定することはできる。

```json
"compiler": ["python", "verify_candidate.py", "--source", "{source}", "--object", "{object}", "--workdir", "{workdir}"]
```

- `{source}`: 今回確認するジャンボ.cpp
- `{object}`: ジョブ専用オブジェクト出力先
- `{workdir}`: ジョブ専用の一時ディレクトリ（プロセスのcwdとは別）
- `{pdb}`: ジョブ専用コンパイラPDB出力先

ラッパーは必ず指定された候補ソースをコンパイルし、成功時0、失敗時非0で終了する。
MSBuildを使うなら、候補をClCompile入力に組み込み、IntDirやPDB等をジョブ間で
分離する処理が必要。**単に元の.vcxprojをビルドするだけでは候補の検証にならない。**
このMSBuild用ラッパーやターゲットの自動生成は未実装。

## 0.2.0のローカル動作確認

- Linux: GCC 13.3.0で、Clangなしの探索と索引判定併用を確認。
- Windows: Visual Studio 2022のMSVC 19.44.35215（x64）、Python 3.12.10で確認。
  Clangなしの探索と、Clang 19.1.5で解析してMSVCで確認する探索の両方を実行。
- 両環境で8ワーカーを指定。衝突する3ソースを確認済み2グループに分割。
  単体テストでは空白を含むパス、相対インクルード、マクロ指定、標準ライブラリ、
  エクスポート後の再コンパイルを確認した。
- 両環境で解析キャッシュを再利用できることを確認。

これはサンプルとテストによる確認であり、任意の既存.vcxproj/.propsを自動再現する
検証ではない。対象プロジェクトの設定を合わせ、通常ビルドでも確認する。

参考: [MSBuildとC++プロジェクト](https://learn.microsoft.com/en-us/cpp/build/msbuild-visual-cpp)、
[プロパティシート](https://learn.microsoft.com/en-us/cpp/build/create-reusable-property-configurations)、
[MSVCコンパイラオプション](https://learn.microsoft.com/en-us/cpp/build/reference/compiler-options-listed-alphabetically)、
[ClangのMSVC互換性](https://clang.llvm.org/docs/MSVCCompatibility.html)。

### 候補をコンパイルせずに全診断例を検査する

```bat
python -m jumbo_helper --config jumbo_config.json --checker indexed --prepare-contexts --analysis-jobs 8 --result-file out/prediction.json
```

`groups` の各候補を記載順に判定します。全ソースを重複なく分割した設定なら、分割全体の重複シンボル予測も `link_risk` に出力します。単独構文エラーなら事前準備で停止し、ログにソースと診断が出ます。このコマンドはオブジェクトを生成せず、候補の構文解析もリンクも行いません。焼きなましに同じ索引を使うには `--optimize` を追加します（この場合は従来どおりベスト更新候補を実コンパイルします）。

事前準備では、別ソースから流入し得る直接記述された無条件のマクロ（オブジェクト形式または単純な仮引数リストの関数形式）と pack(n) を収集します。参照するソースだけを、その値で個別に Clang -fsyntax-only に通し、失敗診断をメモリに保存します。A.cpp と B.cpp を合体して事前に総当たりする処理はありません。候補評価は、ファイル順に状態を更新して記録を参照します。Clangのターゲット、言語規格、インクルード先、定義はプロジェクトに合わせてください。

追加解析は1ソースにつき最大16条件で、設定を1つ変えた場合から試し、残り枠では2つの組み合わせも試します。依存ヘッダーのない元ソースの __INCLUDE_LEVEL__ はジャンボから直接取り込む深さ1を調べます。候補に未検査の組み合わせが現れる、上限で未検査になる、先行ソースが不足していた名前を供給し得る場合など、確認モードでは既知の失敗が他になければ `unknown` を返します。追跡対象外のヘッダー由来の状態、複雑なマクロ、テンプレートや宣言の相互作用は見逃しや誤棄却があり、`pass` は予測です。設定JSONの出力欄 `configuration.context_variants` に追加解析の件数を記録します。追加条件の結果は実行ごとに準備し、旧形式の単独解析キャッシュも初回は作り直します。

### コンパイル時とリンク時の診断コード

探索の COMPILE FAIL 行と結果JSONの checks[].diagnostic_codes に分類を記録する。

下表は、[各コードの代表例（ソース全文と実診断）](reports/diagnostic-examples.html)を1件ずつ照合した結果です。
**検出**は候補をコンパイル・リンクする前に棄却できたもの、**見逃し**は実際には失敗する例が高速判定を通過したものです。右端に同じコードでも結果が変わる範囲を示します。
軽量列は `--anneal on --repair-link-risk` のソース検査、索引列は `--checker indexed` の単独Clang解析後の高速判定です。条件付き索引列は前述の `--prepare-contexts` も指定した結果です。各列は独立に測定し、失敗キャッシュ、ハイブリッドの再解析、実ビルドによる判定は含めていません。軽量検査はVC++でも使えますが、この表の正解ラベルはLinux上のClang 18、C++17、`-Werror=macro-redefined` での実測です。

| コード | 代表例で観測した診断 | 軽量検査 | Clang索引 | 条件付き索引 | 原因の事前判定範囲 |
|---|---|---|---|---|---|
| JBH-C101 | マクロを異なる値で再定義 | 検出 | 検出 | 検出 | 警告をエラーにする設定で、異なる元 .cpp の無条件の #define を順序付きで照合。同一定義と途中の #undef を区別する |
| JBH-C102 | 名前空間内の同名定数を二重定義 | 検出 | 検出 | 検出 | 軽量は直接記述された単純な変数・関数定義。索引は型や一部のヘッダー由来の再定義も対象。全テンプレートには対応しない |
| JBH-C103 | 二つの using namespace で名前が曖昧 | 見逃し | 検出 | 検出 | グローバルな using namespace から流入する変数と、後続のグローバル関数内の非修飾参照をASTから照合。任意の名前探索には対応しない |
| JBH-C104 | 同じ引数のデフォルト値を再指定 | 見逃し | 検出 | 検出 | 索引で引数位置の重複を照合 |
| JBH-C105 | 同じ関数の noexcept が不一致 | 見逃し | 検出 | 検出 | 索引で例外指定・constexpr の不一致を照合 |
| JBH-C106 | 同じ関数に C と C++ の言語リンケージ | 見逃し | 検出 | 検出 | 明示された言語リンケージと関数シグネチャを照合。静的な宣言順の検査も行う |
| JBH-C107 | 戻り値の型だけ違う同名関数 | 見逃し | 検出 | 検出 | 索引で関数・変数の型や型エイリアスの不一致を照合 |
| JBH-C108 | 関数名と変数名の衝突 | 見逃し | 検出 | 検出 | 索引で異種の宣言や名前空間名との衝突を照合 |
| JBH-C109 | 同名の struct と union を宣言 | 見逃し | 検出 | 検出 | 索引でタグ種別や enum の基底型・スコープ指定を照合 |
| JBH-C110 | pack の漏洩で static_assert が失敗 | 見逃し | 見逃し | 検出 | 単純な #pragma pack(n) を与えた単独解析でレイアウト依存の失敗を記録。pack(push/pop) のスタックは追跡しない |
| JBH-C111 | ガード用マクロにより型定義が消える | 見逃し | 見逃し | 検出 | ガードに影響するマクロ値で単独解析。先行ソースが未宣言名を供給し得る場合は確定しない |
| JBH-C112 | マクロ置換で int void; が生じる | 見逃し | 見逃し | 検出 | 観測された単純なマクロ値で展開後の構文を単独解析。任意のトークン列の再展開はしない |
| JBH-C113 | 結合後だけ #error が有効 | 見逃し | 見逃し | 検出 | 単独解析時に条件を切り替えて #error の発火を記録。3条件以上の組み合わせは列挙しない |
| JBH-C114 | 関数形式マクロの引数個数が不一致 | 見逃し | 検出 | 検出 | 索引で認識できた固定引数のマクロと後続の呼び出し・宣言を照合 |
| JBH-C115 | ポインタ代入で const が欠落 | 見逃し | 見逃し | 検出 | 置換後の const を含む型で単独解析し、代入失敗を記録 |
| JBH-C116 | 呼び出しに適合する関数・コンストラクタがない | 見逃し | 見逃し | 検出 | 引数が変わる条件で単独解析し、候補なしの診断を記録。先行ソースが同名の候補を供給し得る場合は確定しない |
| JBH-C117 | 条件分岐で消えたメンバーを参照 | 見逃し | 見逃し | 検出 | 条件付きメンバーの有無を変えて単独解析し、参照失敗を記録 |
| JBH-C199 | その他の結合失敗。例は削除済み関数の呼び出し | 見逃し | 見逃し | 検出 | 削除済み関数の呼び出しが有効になる代表例は検出。未分類の全エラーに対する規則はない |
| JBH-C000 | 単独の .cpp に構文エラー | 見逃し | 単独解析で失敗 | 単独解析で失敗 | Clangが準備段階でエラーを返す。高速な候補照合での検出件数には含めない |
| JBH-L200 | 外部定数の重複。診断にジャンボ名2個の証拠なし | 重複を検出 | 対象外 | 重複を検出 | 検査に渡したグループ間の外部定義を照合。未入力の外部ライブラリとの衝突は対象外 |
| JBH-L201 | 外部定数の重複。診断にジャンボ名2個あり | 重複を検出 | 対象外 | 重複を検出 | L200と同じ簡易検査。L200/L201の番号の区別は実際の診断行で決まる |

コンパイル失敗の代表例18件（C101～C117とC199）のうち、軽量検査で2件、通常のClang索引で10件、条件付き索引で18件を検出。リンクの代表例2件は軽量検査で両方の重複を検出しました。各コード1例の結果で、実プロジェクトの検出率ではありません。

初期134ケースの正順・逆順も保存済みのClang 18の正解と照合しました。候補の再コンパイルはしていません。

| 実際の結果 | 高速判定 pass | fail | unknown |
|---|---:|---:|---:|
| 成功（128通り） | 127 | 0 | 1 |
| 失敗（140通り） | 0 | 132 | 8 |

不明9通りの内訳は、マクロで宣言名が変わる1通り、別ヘッダーのガード名重複2通り、部分的なガードや無効な pragma once による再展開4通り、呼び出しのオーバーロード候補が増える2通りです。最後の2通りは実際には成功と失敗が1件ずつあります。確認モードの結果JSONの `prediction.reasons` に不明の根拠を出します。探索では不明だけを根拠に候補を棄却せず、ベスト更新候補の実検証に回せます。候補の解析を許容できる場合は、不明の組み合わせだけジャンボを作って同じ設定のClangで `-fsyntax-only` を実行すれば、オブジェクトを生成せずに構文・意味解析まで確認できます。リンクの確定には実際のライブラリと利用側リンクが必要です。

C101 の判定にはマクロ再定義をエラーにするコンパイラ設定（MSVC プリセットの既定 /we4005 など）を使用します。事前に置換内容を記録し、異なるソースの定義を同じ順に再生します。条件付きの定義・解除はその名前の追跡を中断し、include を挟んだときは既知の定義を消去します。警告設定を変える pragma、raw 文字列などを含む入力も保守的に扱うため、これらの境界を越える衝突は見逃すことがあります。
高速判定が返すのは候補の棄却や重複リスクで、JBH番号は実際の診断から付与します。マクロの影響を「不明」とする保守判定はこの表の「検出」に含めません。

C114～C117 の再現例は Clang 18 で確認した。MSVC の診断番号との対応は未検証。

同じ定数名でも、内部リンケージなら同一ジャンボ内でC102、外部リンケージなら別ジャンボのリンクでL201となることがある。
コードは発生段階と診断内容を示す。単独で通るかは単独検証結果で確認する。
外部ビルド後、テキストログを次のコマンドで読み込み、該当行・元の診断を別のログに保存する。

~~~bat
py -m jumbo_helper.diagnostics build.log > conflicts.log
~~~

MSVCのLNK4006（通常は警告）・LNK2005や英語のmultiple definition of / duplicate symbol: を対象とする。
件数は診断行の数。入力はUTF-8、BOM付きUTF-16、日本語CP932に対応する。0件はリンク成功を意味しない。

[初期134ケースの正順・逆順の分類一覧](tests/DIAGNOSTIC_CODES.md)。同じケースでもコンパイラによって診断や成否は異なる。例えばガード名の衝突とマクロの漏れはどちらも型名の欠落として現れ得る。実行時のコードは診断で区別できる範囲を示す。

[診断コード別のC++再現例（HTML）](reports/diagnostic-examples.html)には、各入力ファイル、コンパイル順、実測した診断を掲載している。

### 診断コード別の実装行

実装の基準はコミット `dc763d8`。各行は上記HTMLの代表例で使う主な判定箇所です。右端は実際の診断文にJBH番号を付ける箇所です。

| コード | 代表例 | 事前判定の関数と実装行 | 見ている情報 | 診断の分類行 |
|---|---|---|---|---|
| JBH-C000 | 単独ソースの構文エラー | `prepare` [checker.py:277](jumbo_helper/checker.py#L277) | 単独 Clang 解析の終了コードを確認。候補評価前に準備が停止する。 | [diagnostics.py:37](jumbo_helper/diagnostics.py#L37) |
| JBH-C101 | マクロ再定義 | `MacroRedefinitions.conflict` [macro_redefinition.py:105](jumbo_helper/macro_redefinition.py#L105) | 別ソースが同名マクロを異なる定義で上書きするかを照合。警告エラー化時に使う。 | [diagnostics.py:27](jumbo_helper/diagnostics.py#L27) |
| JBH-C102 | 同一ジャンボ内の定数再定義 | `_collision` [checker.py:360](jumbo_helper/checker.py#L360) | 同名変数の両方が定義かを調べる。軽量検査でも元ソースの異なる定義を照合する。 | [diagnostics.py:28](jumbo_helper/diagnostics.py#L28) |
| JBH-C103 | using namespace による名前の曖昧性 | `FastChecker._group_conflicts` [fast.py:331](jumbo_helper/fast.py#L331) | 非修飾参照先と、先行ファイルから流入した同名変数の名前空間を比較。 | [diagnostics.py:29](jumbo_helper/diagnostics.py#L29) |
| JBH-C104 | デフォルト引数の再指定 | `_collision` [checker.py:350](jumbo_helper/checker.py#L350) | デフォルト値を指定した引数位置に重なりがあるかを比較。 | [diagnostics.py:17](jumbo_helper/diagnostics.py#L17) |
| JBH-C105 | noexcept・constexpr の不一致 | `_collision` [checker.py:346](jumbo_helper/checker.py#L346) | 戻り値と noexcept を含む型を比較。constexpr の比較は同じ関数の352行目。 | [diagnostics.py:18](jumbo_helper/diagnostics.py#L18) |
| JBH-C106 | 明示的な言語リンケージの不一致 | `FastChecker._group_conflicts` [fast.py:339](jumbo_helper/fast.py#L339) | 同じシグネチャの C / C++ 指定を比較。extern の後の static は別途 _collision で検査。 | [diagnostics.py:19](jumbo_helper/diagnostics.py#L19) |
| JBH-C107 | 戻り値型・宣言型の不一致 | `_collision` [checker.py:346](jumbo_helper/checker.py#L346) | 同じ引数の関数の戻り値を比較。変数型は358行目、型別名は372行目。 | [diagnostics.py:20](jumbo_helper/diagnostics.py#L20) |
| JBH-C108 | 関数名と変数名の衝突 | `_collision` [checker.py:381](jumbo_helper/checker.py#L381) | 同じ名前の異種宣言を検出。名前空間との衝突は375行目。 | [diagnostics.py:21](jumbo_helper/diagnostics.py#L21) |
| JBH-C109 | struct / union などのタグ不一致 | `_collision` [checker.py:366](jumbo_helper/checker.py#L366) | タグの種類や enum のスコープ指定・基底型を表す値を比較。 | [diagnostics.py:22](jumbo_helper/diagnostics.py#L22) |
| JBH-C110 | pack による static_assert 失敗 | `ContextIndex.evaluate` [context_index.py:186](jumbo_helper/context_index.py#L186) | pack 値を与えた単独解析の失敗を照合。 | [diagnostics.py:23](jumbo_helper/diagnostics.py#L23) |
| JBH-C111 | ガードの影響で型名が消える | `ContextIndex.evaluate` [context_index.py:186](jumbo_helper/context_index.py#L186) | ガード用マクロを与えた単独解析の失敗を照合。 | [diagnostics.py:24](jumbo_helper/diagnostics.py#L24) |
| JBH-C112 | マクロ展開後の構文エラー | `ContextIndex.evaluate` [context_index.py:186](jumbo_helper/context_index.py#L186) | 宣言名が void に置換される条件での単独解析の失敗を照合。 | [diagnostics.py:25](jumbo_helper/diagnostics.py#L25) |
| JBH-C113 | 条件付き #error | `ContextIndex.evaluate` [context_index.py:186](jumbo_helper/context_index.py#L186) | #error が有効になる条件での単独解析の失敗を照合。Clangの指令行を使う分類は diagnostics.py の47行目。 | [diagnostics.py:26](jumbo_helper/diagnostics.py#L26) |
| JBH-C114 | 関数形式マクロの引数個数不一致 | `FastChecker._macro_conflicts` [fast.py:361](jumbo_helper/fast.py#L361) | 前のファイルのマクロが要求する個数と、後の出現箇所の引数個数を比較。 | [diagnostics.py:13](jumbo_helper/diagnostics.py#L13) |
| JBH-C115 | 代入・型変換の不一致 | `ContextIndex.evaluate` [context_index.py:186](jumbo_helper/context_index.py#L186) | const が付く条件での単独解析の失敗を照合。 | [diagnostics.py:14](jumbo_helper/diagnostics.py#L14) |
| JBH-C116 | 適合する関数・コンストラクタなし | `ContextIndex.evaluate` [context_index.py:186](jumbo_helper/context_index.py#L186) | 引数の型が変わる条件での失敗を照合。先行ソースが診断中の名前を供給し得る場合は不明。 | [diagnostics.py:15](jumbo_helper/diagnostics.py#L15) |
| JBH-C117 | メンバー参照失敗 | `ContextIndex.evaluate` [context_index.py:186](jumbo_helper/context_index.py#L186) | メンバー宣言が消える条件での単独解析の失敗を照合。 | [diagnostics.py:16](jumbo_helper/diagnostics.py#L16) |
| JBH-C199 | その他の結合失敗 | `ContextIndex.evaluate` [context_index.py:186](jumbo_helper/context_index.py#L186) | 代表例は削除済み関数の呼び出し。既知の失敗条件を照合。その他の失敗すべてを予測する汎用規則はない。 | [diagnostics.py:54](jumbo_helper/diagnostics.py#L54) |
| JBH-L200 | 重複定義。診断からジャンボ名2個を確認できない | `_make_predictor.evaluate` [link_risk.py:314](jumbo_helper/link_risk.py#L314) | 同じ外部シンボルを定義するグループが複数あるかを検査。 | [diagnostics.py:67](jumbo_helper/diagnostics.py#L67) |
| JBH-L201 | 重複定義。診断に異なるジャンボ名2個以上 | `_make_predictor.evaluate` [link_risk.py:314](jumbo_helper/link_risk.py#L314) | L200と同じ重複リスクを予測し、診断行のオブジェクト名で番号を区別。 | [diagnostics.py:65](jumbo_helper/diagnostics.py#L65) |

条件付き索引の8行は同じ辞書照合を使います。事前準備で[元の .cpp を条件付きで単独解析](jumbo_helper/context_index.py#L121)し、[診断を分類](jumbo_helper/context_index.py#L134)して[条件別に保存](jumbo_helper/context_index.py#L142)します。候補評価では[保存済み失敗の有無](jumbo_helper/context_index.py#L186)と[先行ソースによる名前の供給](jumbo_helper/context_index.py#L187)を調べます。

C102の[軽量検査](jumbo_helper/link_risk.py#L196)と、L200/L201の[焼きなまし中の差分更新](jumbo_helper/link_risk.py#L275)も同じ代表例に対応します。C000で準備が停止する経路はエラーログを返します。表のC000分類行は実コンパイルで単独失敗を分類するときに使われます。

## 実プロジェクトで最終検証

Windows の VS Developer Command Prompt で実行する。例として、エディタ `Editor.exe` が静的ライブラリ `Core.lib` をリンクする構成を使う。

| 設定JSONの項目 | 指定するファイル | 実行時のログと処理 |
|---|---|---|
| `final_build.project` | `Core/Core.vcxproj`（ジャンボ化したい静的ライブラリ） | 候補の分割で `Core.lib` を作り、アーカイバの終了コード・重複診断・成果物を確認する。 |
| `final_build.consumer` | `Editor/Editor.vcxproj`（そのライブラリを直接リンクする EXE または DLL） | `final build: consumer` でエディタ側をリビルドし、今回作った `Core.lib` がリンクに使われたかを確認する。 |

**どのプロジェクトを consumer に選ぶか。** 普段の Visual Studio ビルドで、その `.lib` を直接リンクしているアプリ、DLL、またはテスト実行ファイルの `.vcxproj` を指定する。リンク関係は利用側の既存のプロジェクト参照やリンカー設定（`.props` を含む）で用意しておく。たとえばアプリが DLL を使い、その DLL が `Core.lib` をリンクする構成なら、DLL のプロジェクトを選ぶ。利用側が複数ある場合、1回に検証できるのは指定した1件。別の利用側を確認するときは `consumer` を切り替える。

次の例は `jumbo.json` と同じフォルダに `Core/`、`Editor/`、`src/` がある配置を想定する。既存の設定JSON（`sources` や `compiler` を設定済み）に次の項目を追加する。

~~~json
{
  "standalone_sources": ["src/registration.cpp"],
  "final_build": {
    "project": "Core/Core.vcxproj",
    "consumer": "Editor/Editor.vcxproj",
    "configuration": "Release",
    "platform": "x64",
    "msbuild": "MSBuild.exe",
    "timeout_seconds": 1800
  }
}
~~~

project・consumer・standalone_sourcesの相対パスは設定JSON基準。standalone_sourcesは任意で、各ファイルはsourcesにも列挙する。
探索は従来の compiler 設定で実行する。最終検証では元プロジェクトの.propsとビルド設定を使う。
同じジャンボに入れる.cppの個別コンパイル設定は揃えること。生成ジャンボは先頭.cppのコンパイル項目メタデータを引き継ぐ。
PCH作成ファイルや異なる設定を必要とする.cppは単独固定する。

~~~bat
py -m jumbo_helper --config jumbo.json --checker compiler --optimize --initializer split --jobs 8 --result-file out/check.json --output-dir out/verified
~~~

MSBuild は各プロジェクトの出力・中間ディレクトリを使用する。既定ではライブラリを Rebuild し、利用側は既存の .obj を使える Build でリンクする。
依存プロジェクトは事前にビルドしておく。利用側では BuildProjectReferences=false を指定する。
一時生成した.targetsを ForceImportAfterCppTargets で読み込み、今回の元.cppだけを候補に置換する。
同プロパティを既に独自利用している構成はそのまま併用できない。ソリューション専用のプロパティはプロジェクト単体でも解決できるように設定する。
各段階の終了コード、Lib/Linkターゲットの完了、成果物の存在、利用側が候補.libを参照した記録で確認する。
参照確認には link.read.*.tlog または英語・日本語の /VERBOSE:LIB 検索行を使用する。
`--final-build` 単独では LNK4006 も失敗として扱う。実リンク修復時は、単独にした別々の元 .obj 同士の LNK4006 に限り、ライブラリ作成が正常終了したら警告を記録して利用側の実リンクで判定する。利用側の重複定義、/FORCE による LNK4088、ライブラリ作成自体の失敗は採用を妨げる。対象プロジェクトはこの検証と他の VS ビルドで同時に使わない。

例えば `red/shader.cpp` と `blue/shader.cpp` が同じ名前空間の `extern const` の実体を定義している場合、通常コマンドで両方を単独化できます。0.11.1 では、片方を旧ジャンボから復元し、もう片方の「ビルドから除外」を解除する構成でも、MSBuild のオブジェクト出力とライブラリへの入力を照合します。単独化後、指定した EXE/DLL が取り込む定義元の .obj が0本または1本なら、この重複は実リンクを妨げません。両方の .obj が必要で同じ外部定義が衝突し続ける場合は `verified=false` で終了し、診断が `run.log` に残ります。

**設定やログで迷ったとき**

- `invalid final_build.consumer` が出たら、メッセージ末尾の絶対パスに利用側の `.vcxproj` があるか確認する。設定JSONを `tools/` に置く配置なら、上の例のパスは `../Core/Core.vcxproj` と `../Editor/Editor.vcxproj` になる。
- `consumer link tracking did not confirm the candidate library` が出たら、指定した構成・プラットフォームで利用側が参照する `.lib` のパスを確認する。別フォルダの同名ライブラリを使っている場合もある。
- 静的ライブラリしか手元にない場合は `--compile-only --repair-link-risk` で簡易検査と分割修復を実行できる。通常の実リンク検証には利用側のプロジェクトが必要。
- `--repair-link` は実ビルド検証を含む。重複定義が出ると分割を変えて再ビルドするため、ログに何度も `project` や `consumer` が現れる。同じ `attempt` 番号は同じ分割案を表す。

### 元ファイルの単独固定

--standalone src/registration.cpp を繰り返すか、上記JSONで設定する。単独固定だけでも使用できる。
探索時も元ファイルを直接コンパイルし、プロジェクト検証時は既存のClCompile項目を使う。
manifest.json の build_inputs がビルドする順序付き入力一覧で、ジャンボは出力先からの相対パス、単独元ファイルは絶対パス。
手動でVSに取り込む際は生成ジャンボに入った元.cppだけをビルドから外し、単独元ファイルを残す。
--resume は前回の単独固定（自動修復で単独にしたものを含む）を引き継ぐ。

### 保存したリンクログから修復する

たとえば `Core.lib(jumbo_0030.obj)` と `jumbo_0038.obj` の両方に `A::B::C::Surface` が定義されていた場合、その2つのジャンボから定義元を探せます。**失敗したビルドのログ、そのときの manifest、同じ版の元ソース**を用意してください。manifest の `build_inputs` と `groups` を対応付けて調べるので、ジャンボの番号が飛んでいても使えます。

VS Developer Command Prompt で次を実行します。設定JSONの `final_build.project` には静的ライブラリ、`final_build.consumer` には実際にリンクが失敗した EXE/DLL のプロジェクトを指定します。出力先には新しいディレクトリを使用します。

```bat
python -m jumbo_helper --config jumbo_config.json --checker compiler --optimize --anneal off --jobs 8 --resume out/jumbo/manifest.json --link-log build.log --result-file out/fixed-result.json --output-dir out/jumbo-fixed
```

1. MSVC の LNK2005・LNK4006、GNU ld の `multiple definition of`、LLVM lld の複数行の `duplicate symbol` から、シンボル名とオブジェクト番号を取得します。ログは UTF-8、BOM付きUTF-16、日本語CP932を読めます。LNK1169 だけの要約では対象を特定できないため、最初の重複診断を含むログを使ってください。
2. 対象のジャンボとその include を調べます。入れ子の名前空間内の定義、`const char A::B::C::Surface[] = ...;` のような修飾名、型の別名、マクロを配列長に使う定数が対象です。ヘッダーの `extern` 宣言だけの .cpp、無名名前空間、`static`、コメントやシェーダ文字列内の同名テキストは定義元から除きます。マクロが変数名そのものを生成するなど定義を特定できない場合は、その診断が指すジャンボの元ソースをまとめて単独に戻す候補を使います。
3. 両方の .cpp が共有ヘッダーの `extern` を読んでいて各自に実体がある場合、両方を `standalone_sources` に固定します。ほかの .cpp の先行宣言によって初めて外部定義になるケースでは、その影響を受けた定義元を優先します。新しく単独にした元 .cpp と残ったグループのコンパイルを確認してから、ライブラリと利用側を実ビルドします。
4. `fixed-result.json` の `link_log_repair.source_matches` に完全修飾名、ジャンボ番号、元ソース、定義のファイルと行が残ります。診断から候補にした定義で外部リンケージの根拠をソースで確認できなかったものには `linkage_unconfirmed` が付きます。`unresolved_jumbo_numbers` はジャンボ全体を単独に戻した番号です。実行中はリンク報告ログの `LINK DIAGNOSTIC`、`LINK SOURCE`、`LINK IMPORT`、`LINK STAGE` で追えます。

成功した分割は `out/jumbo-fixed/manifest.json` の `build_inputs` に出力されます。次回はこの manifest を `--resume` に渡せば、同じ設定JSONで単独指定を引き継げます。元 .cpp や .vcxproj の編集は不要です。実リンク修復時の一時ターゲットは、manifest のフルパスで旧ジャンボを置き換え、設定の `sources` にある元 .cpp を次のように扱います。

| 対象の構成での元 .cpp の状態 | 検証時の扱い |
|---|---|
| `ClCompile` が1件ある | その項目の設定を使います。「ビルドから除外」の項目も今回のビルドで有効にできます。 |
| `ClCompile` が0件で、その .cpp を含んでいた旧ジャンボが1件有効 | その旧ジャンボのコンパイル設定で項目を一時的に復元し、各入力が個別の .obj を作るようにします。修復後の manifest には再開に使う旧ジャンボと元ソースの対応も残ります。 |
| 元の項目が重複している、または0件で引き継ぐ旧ジャンボを特定できない | 対象の元 .cpp を示して停止します。失敗時の構成・プラットフォームと旧ジャンボのパスを確認してください。 |

この方法が効くのは、元 .cpp を別々のアーカイブメンバーに戻すことで、指定した利用側が重複する両方を取り込まずに済む場合です。両メンバーの別の関数を参照する場合や `/WHOLEARCHIVE` などで両方を取り込む場合、定義はリンク時に衝突します。実リンクが失敗すると `verified=false`・終了コード2となり、確認済みジャンボは出力されません。複数の EXE/DLL がある場合の確認範囲は指定した利用側ごとです。

利用側をビルドできない環境では、次のコマンドでコンパイラを起動せずに定義元と分割案を確認できます。GCC/Clang のプロジェクトでも使えます。`-I` でヘッダー検索先を追加でき、`--repair-dir` を省略すると結果JSONの表示だけになります。出力された候補の `verified_at_search_time` は `false` です。

```bat
python -m jumbo_helper.link_risk out/jumbo/manifest.json --link-log build.log -I include --repair-dir out/jumbo-candidate
```

### 焼きなましを省いて実リンクで速く確認する

初めて実行する場合も、元 .cpp から分割を作り直す場合も、次の1コマンドで split から実リンク修復まで行えます。入力は設定JSONと現在のソース、ライブラリと利用側の VC++ プロジェクトです。過去の manifest や build.log は不要です。

```bat
python -m jumbo_helper
```

`--resume` を省いた通常の最適化では、最初に一度だけ MSBuild で対象構成・プラットフォームの有効な `ClCompile` を列挙します。この工程はコンパイラを起動しません。`.props` から取り込んだ項目も対象です。旧ジャンボを検出した場合は、そこから元 .cpp とビルド設定の対応を復元し、今回の分割は設定の `sources` から新しく作ります。ログの `LINK INPUT existing jumbo` で認識したファイルを確認できます。

自動認識の対象は `jumbo_0030.cpp` や `Jumbo0038.cpp` のような番号付きファイルで、内容が設定済みの元ソースへの `#include "..."` とコメント・空行だけのものです。include 先は絶対パスか旧ジャンボからの相対パスで指定できます。対象ソースと別のコードや条件付き include が混在する場合は、取り除くと動作が変わり得るため、ファイル名と行を表示して止まります。元 .cpp が「ビルドから除外」の場合やプロジェクト項目から削除済みの場合の扱いは、上の表のとおりです。

`final_build.project` と `final_build.consumer` を設定する。ライブラリは候補ごとに Rebuild する。利用側には Build を使い、MSBuild の依存追跡で再利用できる .obj を残す。試行専用のリンク追跡と `/INCREMENTAL:NO` で今回のライブラリを使った実リンクの証拠と成果物を確認する。初回やソース・依存関係が変わった場合は利用側のコンパイルも発生する。

重複定義が出たら診断に現れたジャンボ内でシンボルの定義と先行宣言を走査し、定義を持ち込んだ元の .cpp だけを単独にした案を試す。特定できない場合や検証に失敗した場合は、診断に現れたジャンボ全体、次に全入力を単独にした案へ進む。最大4案で、同じ案は省き、最初の成功で終了する。探索中の実リンクと成功後の再結合は省略する。字句解析で扱えない型・テンプレート・装飾名などでは候補を特定できない場合がある。採用には実リンクの確認が必要。

部分修復で新たな重複が露出した場合、次の案は直前の試行でのジャンボ番号から分割対象を引き直す。タイムアウト、MSBuildの起動失敗、検証証拠不足、対象ファイルを開けない診断（LNK1104など）の場合は再分割を打ち切る。`LINK STOP` は停止理由、`LINK SKIP` はすでに試した単独化の組み合わせを表す。全ソースを単独にしても失敗する場合は `verified=false` となる。

独立したジャンボの原因走査は `--jobs` を上限に並列化し、各ジャンボ内の宣言はソース順に調べる。`LINK SCAN completed=2 peak=2/8` は2グループを走査し、設定8枠のうち最大2枠を同時に使ったことを示す。利用側はライブラリ完成後にリンクする。分割案どうしは同じ MSBuild 出力先を使うため順次検証する。

遅いときは、通常ログと同じフォルダの `run.link-日時-PID.log` を確認する（`--log-file` を変更すると先頭名も変わる）。進行中や中断後にも開ける。このファイルには試行番号と理由（original、definition-sources、implicated-groups、all-originals）、シンボルと候補ソース・行番号、ビルド段階、経過秒、定期進捗が残る。報告時は該当実行のファイルを選ぶ。ファイル名・絶対パス・診断に含まれる社内名称は共有前に確認する。

通常の最適化でもリンク検証の報告ログを作成する。終了後は結果JSONの `link_report_file` にパスが残る。例えば `--run-dir out/first` で実行中なら次のコマンドで確認できる。自動の出力先を使う場合は起動時の `RUN DIRECTORY` に表示されたパスを使う。

```powershell
$report = Get-ChildItem .\out\first\run.link-*.log | Sort-Object LastWriteTime -Descending | Select-Object -First 1
Get-Content -LiteralPath $report.FullName -Tail 20 -Wait -Encoding UTF8
```

報告には対象実行のこのファイルを使う。`LINK ENV` と `LINK SETTINGS` は環境と設定、`LINK FAILURE` は重複診断、`LINK ERROR` はその他のリンク検証エラー。60秒以上進捗に変化がないと、ハートビートで `LINK WAIT` に工程・MSBuild PID・Python呼び出し位置を記録する。これはハング確定を意味しない。巨大な診断の全文は通常の run.log に残る。Ctrl+C がPythonに届けば `INTERRUPTED` も記録する。

`result.json` の `final_build.source_matches` に原因候補、`final_build.attempts[].strategy` に試行理由、各 `stages[]` に `elapsed_seconds`、`msbuild_target`、`linked_library` を記録する。

### リンク衝突の自動修復

修復候補をより広く試す場合は `--repair-link` を追加する。このモードでは、最初の最終検証で重複定義が出たら、
診断行のジャンボ.obj番号から対象を特定し、シンボルの定義元だけを単独にした案を最初に試す。これでリンクできれば終了する。残る場合は片側・反対側・両側を元.cpp単位へ戻す候補を試す。
グループ数が少ない候補から再ビルドし、特定範囲で解消できない場合は全ソースの単独ビルドも試す。
通った単独元ファイルを元グループ内で順次再統合し、実ビルドで成功した変更だけを採用する。
最少グループ数は保証しない。重複以外の単純なビルドエラーだけで修復探索を開始することはない。
時間制限は各MSBuild起動ごとに適用する。探索時間とは別に、候補ごとに再ビルド時間がかかる。

結果JSONの compile_verified は探索分割のコンパイル成否、final_build.verified は要求したプロジェクト検証の成否。
final_build.attempts に各候補・単独元ファイル・段階別成否・診断を、selected_attempt に採用試行の0始まりの番号を記録する。
検証を要求した実行で最終検証が失敗すると verified=false、終了コード2となり、未検証案はエクスポートしない。
成功時のエクスポートには再利用できる candidate.targets も入る。通常のプロジェクト設定へ戻した後は通常条件でRebuildする。

### コンパイルせず、別ジャンボ間の外部変数・自由関数の重複候補を調べる

同じ静的ライブラリの保存済み分割に対して実行する。VC++環境の初期化や consumer の指定は不要。

```bat
python -m jumbo_helper.link_risk out\result.json
python -m jumbo_helper.link_risk out\jumbo\manifest.json -I include -I thirdparty\include
```

JSON の collisions にシンボル名、0始まりのグループ番号、定義元のファイル・行と先行宣言が出る。終了コードは検出あり1、該当なし0、入力エラー2。-I は実行ディレクトリ基準。best_groups または manifest の groups に保存された順で各ソースを読み、現在のソース内容を使用する。

グローバルスコープ・多重の名前空間の変数やポインタの単純な宣言と定義を追う。名前空間の内側に書いた定義のほか、外側に書いた修飾名、型の別名、マクロを長さに使う配列も読める。例えば、名前空間の const int が先に見えた extern 宣言によって外部リンケージになるケースを検出する。

| 追加で調べるケース | 例 |
|---|---|
| 自由関数の本体が複数のジャンボに入る | 共通ヘッダーに `int read(int x) { return x; }` を定義。引数名や値渡しの最上位 const の違いも同じ関数として扱う |
| C リンケージの関数名が重複 | 名前空間が違っても `extern "C" int run(...)` 同士が衝突。先に読んだ宣言から定義へ引き継ぐ場合やブロック形式も対象 |
| C リンケージの外部変数 | 別名前空間でも同じ C 名の変数同士、または C 名が一致する変数と関数。先行する C リンケージ宣言が別.cppの定義に影響するケースも検査 |
| ユーザー定義型の外部変数 | `struct Item slot;` や `model::Item slot{};` のような単純な宣言。const 定義の前に extern 宣言がある場合も対象 |
| 配列・波括弧初期化・スレッドローカル変数の重複 | `int table[] = {1, 2};`、`int count{1};`、`thread_local int id{1};` |

関数は基本型を使った単純な戻り値・引数宣言を対象にする。同名でも int と double のオーバーロード、別の名前空間の C++ 関数、static・inline・constexpr の関数は区別する。型エイリアスや等価な型表記すべての正規化には対応していない。

引用形式のヘッダーはソースと同じ場所、次に -I から探す。山括弧形式は -I から探す。同じヘッダーはグループごとに1回読む。

これはソース上の候補を示す簡易検査。メンバー関数、テンプレート、複雑な宣言、マクロ展開、条件コンパイルや .props の設定、実際のオブジェクト・シンボル選択は再現しない。非アクティブな宣言を拾う場合や見逃しがある。未解決ヘッダーは unresolved_includes に記録する。no_match は対象パターンが見つからなかったという意味で、ライブラリ作成・リンクの成否は --final-build で確認する。

### 重複候補を後処理で分割する

```bat
python -m jumbo_helper.link_risk out\result.json -I include --repair-dir out\jumbo-repaired
```

保存済みの結果JSONとエクスポート済みの manifest.json のどちらでも実行できる。別ソースの先行宣言が定義に影響している候補は、定義を取り込む元.cppの直前で分割し、全グループを簡易再検査する。既知の衝突箇所が減り、新しい箇所が増えない分割を採用する。元の順序と単独指定を維持する。

検出候補がゼロになれば、新規ディレクトリにジャンボ.cppと manifest.json を出力する。ビルド入力は manifest の build_inputs を使う。結果は簡易検査なので verified_at_search_time は false。repair.cuts で分割箇所を確認できる。元の結果・ソースには書き込まない。

候補が残る場合は終了コード1で、新しいジャンボは出力しない。collisions の review が also_predicted_in_original_sources なら、各.cppを単独にした場合も同じシンボルの重複を予測している。共有する定義は1か所に置いて他からは宣言を参照し、各ファイル専用なら内部リンケージにできるかを検討する。no_improving_cut_found は、この手法で改善する境界を見つけられなかったことを表す。実際のリンク成否は利用側プロジェクトで確認する。

### split から簡易リンク修復、出力までを一度に実行する

```bat
python -m jumbo_helper --config jumbo_config.json --checker compiler --optimize --initializer split --jobs 8 --repair-link-risk --result-file out\result.json --output-dir out\jumbo
```

通常の探索後、採用した分割全体をソースから検査する。焼きなましを省くには `--anneal off` を付ける。作業ディレクトリと確認コンパイラに設定した `/I`・`-I` の検索パスを利用する。応答ファイルや .props の展開は行わない。修復で分割を変更した場合、探索中に成功済みの同一順序グループを再利用し、新しいグループだけを指定並列数まで実コンパイルする。結果JSONの link_risk に修復内容が入る。

上の例は簡易検査に加えて、設定した `final_build` でライブラリと利用側を実リンクする。ソース間に重複の予測が残っても、実際のリンク結果で修復の要否を判定する。利用側がない場合は `--compile-only --repair-link-risk` を指定する。その場合は、未解消の予測や修復案のコンパイル失敗があると終了コード2になり、`search_best_groups` に修復前の探索結果が残る。

Windows のリビルド中はステップ番号の直後に `cl=3/8` のように表示します。左は今回起動した MSBuild 配下で観測したコンパイラプロセス数（約1秒ごとに取得）、右は `--jobs` の設定値です。取得前や取得不能時は `?`、リンク中などコンパイラがない時は `0` です。

リビルドの表示例は `cl=6/8 consumer/compile seen=124/380 build=3 try=1 quiet=2s` です。
`seen` はログに名前が現れた異なる入力数／今回の有効な ClCompile 入力数です。コンパイル開始の目安で、完了数ではありません。同名ファイルを区別できない出力や、名前を出さない設定では過少になります。入力一覧の取得前は分母が `?` です。
`setup` はコンパイル開始前、`compile` はコンパイル段階、`consumer/link` は利用側リンク段階、`library/archive` はアーカイブ段階です。
`build` はこの実行で開始したライブラリのリビルド通算番号（利用側も同じ番号）、`try` は今回の分割検証内の試行番号、`quiet` は最後に新しいログや工程を観測してからの秒数です。

最後の工程は `Scanning external symbols`（外部シンボル走査）、`Testing split for duplicate symbols`（再分割案を検査）、`Compiling repaired groups`（修復後コンパイル）、`Rebuilding library project` / `Rebuilding consumer project`（MSBuildによる各プロジェクトのリビルド）と表示する。走査中 は対象グループとソースを表示する。trial は現在の修復候補番号、cuts は採用済みの分割回数、baseline は単独ソースとの比較。MSBuild の attempt は分割案のビルド試行番号で、lib と consumer が同じ番号なら同じ案を検証中。別の PowerShell で `Get-Content .\out\run.log -Tail 15 -Wait -Encoding UTF8` を実行すると、すでに動いている旧版でも最新の WORKING 行に工程名が出る。

各進捗行に、工程開始からの phase_elapsed、前回の記録以降に観測した更新回数 updates、最後の更新からの last_change を記録する。簡易リンク検査ではグループ番号・グループ内の元ソース番号・走査中のヘッダー、修復コンパイルではこの工程の完了件数と実行中のソースが分かる。MSBuild では試行番号・プロジェクト名に加え、ファイルログのサイズと直近の出力を記録する。updates=+0 は新しい動きを観測できていないという意味で、コンパイラやMSBuildが停止したことを示さない。更新間隔は既定10秒で、例えば `--progress-interval 2` で2秒に変更できる。

一括実行の `--jobs N` は、簡易リンク検査の独立したグループ走査（再分割した左右を含む）、新しいグループの確認コンパイル、VC++最終ビルドの ClCompile 並列設定に使用する。実際の同時数は入力数、ビルド設定、コンパイラの対応状況に依存する。簡易走査はスレッドによる並列化で、I/Oは重ねられるがPythonでのCPU処理の高速化率は一定ではない。分割案の採否は順序を維持し、出力先を共有する複数案のMSBuildは順番に実行する。

### 焼きなまし中にリンク衝突を簡易判定する

`--anneal on` の通常の最適化では、
初期解に加え、温度判定・既知のコンパイル結果などを通った各近傍を、現在解に採用する前に検査します。
同じグループ内の定義重複と、グループをまたぐ外部シンボルの重複をメモリ上で調べます。
VC++ の `--checker compiler` でも、この組み合わせならClangを使わず、ソースと解決できたヘッダーの字句解析結果を実行中に再利用します。
グループ内の検査は異なる元 .cpp に直接書かれた単純な変数・関数定義（static や無名名前空間を含む）が対象です。
条件付きコンパイル内の定義はこの検査から除外します。実際にコンパイルが通った順序・組み合わせは、グループ内の判定に優先します。
初期解の検査結果を再利用し、候補で組み合わせやソース順が変わったグループのシンボルだけを更新します。
初期解に重複を予測した場合は、関係するグループのソース順を反転する候補から試します。
重複を予測した候補のための確認コンパイルは省きます。近傍の移動・交換・並べ替えは続くので、同数の別案も探索できます。
評価値はグループ数です。簡易検査で初期解に重複を予測した場合、その個数はベストの上限にしません。

```bat
python -m jumbo_helper --config jumbo_config.json --checker compiler --optimize --initializer split --jobs 8 --repair-link-risk --repair-link --result-file out\result.json
```

この例では `final_build.project` と `final_build.consumer` が必要です。簡易検査とグループのコンパイルを通った初期解・ベスト更新候補を実際にリンクし、失敗した組み合わせを記憶して探索を続けます。
同じグループ数でも、並びや組み合わせが違えば別の候補です。最後の実リンクが採用案と一致するときはその結果を再利用します。
探索中の候補の実ビルド時間は探索時間に含まれます。`--anneal off` では従来の後処理を使います。

利用側プロジェクトがない場合は上のコマンドの `--repair-link` を `--compile-only` に置き換えます。`--repair-link-risk` は残すことで、簡易検査とコンパイルまで確認できます。
マクロ展開や未解決の include などは簡易検査で見落としや誤棄却がありえます。
結果JSONの `stats.link_screen` に検査回数（初期解・再確認を含む）、棄却回数、グループ内の重複による棄却回数（build_rejections）、検査秒数、グループ走査回数、実ビルド失敗候補数を保存します。
探索中に実ビルドした候補と段階別結果は `search_link_attempts` に保存します。
