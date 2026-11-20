# Godot 4.4-stable のC++入力で計測する

Linux x86-64、Clang 18、GCC 13 の標準ライブラリ、Python 3.12、SCons 4.8.1 を使用した。
SCons の実行例は Godot のチェックアウト直下で行う。実験の出力先は新しいディレクトリにする。

```sh
git clone --depth 1 --branch 4.4-stable https://github.com/godotengine/godot.git /tmp/jbh-godot-44
cd /tmp/jbh-godot-44
git rev-parse HEAD  # 4c311cbee68c0b66ff8ebb8b0defdd9979dd2a41
opts=(-Q -j8 platform=linuxbsd target=editor use_llvm=yes optimize=none debug_symbols=no x11=no wayland=no vulkan=no opengl3=no compiledb=yes)
scons "${opts[@]}" compiledb
scons "${opts[@]}" -n > /tmp/godot-dry-run.txt
```

生成ヘッダーや生成C++を元のSConsで用意する。次のコマンドは同じBashセッションで実行する。

```sh
mapfile -t generated < <(sed -E $'s/\033\\[[0-9;]*m//g' /tmp/godot-dry-run.txt | sed -nE 's/^Generating ([^ ]+) [.][.][.]$/\1/p')
scons "${opts[@]}" "${generated[@]}"
```

次に Jumbo Build Helper のリポジトリ直下で実行する。

```sh
python3 tests/run_godot_benchmark.py /tmp/jbh-godot-44 /tmp/jbh-godot-output
```

`compile_commands.json` の作業ディレクトリとソース・出力指定を除いた引数が一致する入力をまとめ、DB の順序で最大48本ずつ探索する。これは16 GiB の実験機で巨大な翻訳単位を8個同時にコンパイルするのを避けるための実験条件。探索できる組み合わせは各バッチ内に限られる。

各バッチに `--checker compiler --initializer split --jobs 8 --search-seconds 1` を用いる。1秒は焼きなましの設定で、初期分割・併合やコンパイラの完了待ちには別途時間がかかる。
Godot の引数に加え、この環境の標準ヘッダーを選択する `--gcc-install-dir=/usr/lib/gcc/x86_64-linux-gnu/13` と Clang プリセットの `-Werror=macro-redefined` を使う。
各バッチのCLI実行時間と、出力したジャンボを再コンパイルする時間を個別に計測し、summary.jsonに記録する。

全バッチが完走した後、元の1,957本と生成したジャンボのクリーンコンパイルを比較する。片方ずつ全入力を1本の待ち行列で処理し、各回最大8並列、同じコンパイラ・引数・一時オブジェクト出力先の条件で計測する。結果は build-times.json に保存する。

```sh
python3 tests/run_godot_benchmark.py /tmp/jbh-godot-44 /tmp/jbh-godot-output --compare-existing
```
