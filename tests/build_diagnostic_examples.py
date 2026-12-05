"""Compile the examples and render an offline Japanese diagnostic reference."""
import argparse
from html import escape, unescape
import re
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from jumbo_helper.checker import Checker, PreparationError
from jumbo_helper.context_index import ContextIndex
from jumbo_helper.fast import FastChecker
from jumbo_helper.link_risk import CandidateLinkScreen, predict
from jumbo_helper.diagnostics import compile_codes, link_code

# code, title, A.cpp, B.cpp, explanation
CASES = [
    ("C101", "マクロの再定義", "#define SIZE 8", "#define SIZE 16",
     "AのマクロがBまで有効。異なる置換内容の再定義を検証フラグでエラー化する。"),
    ("C102", "ファイル内定数の再定義", "namespace cfg {\n  const int Limit = 8;\n}", "namespace cfg {\n  const int Limit = 16;\n}",
     "単独なら各翻訳単位の内部リンケージ。同じジャンボでは cfg::Limit を同じスコープで二度定義する。"),
    ("C103", "名前参照が曖昧", "namespace left { int x; }\nusing namespace left;", "namespace right { int x; }\nusing namespace right;\nint get() { return x; }",
     "Bの x の候補に left::x が加わり、どちらを指すか決められない。"),
    ("C104", "デフォルト引数の再指定", "int read(int n = 1);", "int read(int n = 1);",
     "関数の再宣言は可能でも、すでに見えているデフォルト引数を同じスコープで再指定している。"),
    ("C105", "例外指定の不一致", "int run() noexcept;", "int run();",
     "同じ関数の宣言が同時に見え、例外指定の違いが診断される。"),
    ("C106", "リンケージの不一致", 'extern "C" int run();', 'extern "C++" int run();',
     "同じ関数に異なる言語リンケージを指定している。"),
    ("C107", "戻り値型の衝突", "int read();", "double read();",
     "同じ名前・引数の関数を戻り値型だけで区別できない。"),
    ("C108", "異なる種類の名前が衝突", "int item();", "int item = 1;",
     "先に見えた関数と同じ名前を、Bが同じスコープで変数として定義する。"),
    ("C109", "型の宣言種別が衝突", "struct Item;", "union Item;",
     "同じ型名を struct と union の両方で宣言している。"),
    ("C110", "static_assert 失敗", "#pragma pack(1)", "struct Packet { char c; int n; };\nstatic_assert(sizeof(Packet) > 5);",
     "検証環境では通常のサイズは8。Aのパッキング指定がBに漏れ、サイズが5になり検査に失敗する。"),
    ("C111", "型が見えない", "#define ITEM_DEFINED", "#ifndef ITEM_DEFINED\n#define ITEM_DEFINED\nstruct Item {};\n#endif\nItem value;",
     "AのマクロでBの型定義だけがスキップされ、最後の宣言で型名が見つからない。"),
    ("C112", "マクロ展開後の構文エラー", "#define VALUE void", "int VALUE;",
     "Bの識別子が展開されて int void; となる。診断コードは展開後の型指定エラーを表す。"),
    ("C113", "明示的な #error", "#define LOCAL_MODE", '#ifdef LOCAL_MODE\n#error unexpected local mode\n#endif',
     "AのマクロでBの条件分岐に入り、プリプロセッサが停止する。"),
    ("C114", "関数形式マクロの引数個数不一致", "#define bind_method(x,y,z,w) 0", "struct API { static int bind_method(int, int); };",
     "マクロはクラスのスコープを区別しない。Bのメンバー宣言にも4引数のマクロが適用される。"),
    ("C115", "代入・変換の型不一致", "#define READ_ONLY const", "#ifndef READ_ONLY\n#define READ_ONLY\n#endif\nvoid f(READ_ONLY char *p) { char *q; q = p; }",
     "結合時だけ引数が const char* になり、char* への代入で const が失われる。"),
    ("C116", "呼び出しに適合する候補がない", '#define ARG "abc"', "#ifndef ARG\n#define ARG 1\n#endif\nvoid take(int);\nvoid f() { take(ARG); }",
     "Aの定義が見えるとBの引数型が変わり、適合する関数が見つからない。コンストラクタにも同じ分類を使う。"),
    ("C117", "メンバー参照の失敗", "#define ALTERNATE", "struct Item {\n#ifndef ALTERNATE\n  int tri;\n#endif\n};\nint f(Item item) { return item.tri; }",
     "Aの定義が見えるとItemからtriが消え、Bのメンバー参照が失敗する。"),
    ("C199", "その他の結合失敗", "#define USE_DELETED", "void f() = delete;\n#ifdef USE_DELETED\nvoid g() { f(); }\n#endif",
     "結合すると削除済み関数の呼び出しが有効になる。現在の分類表に専用番号がない診断の一例。"),
    ("C000", "単独コンパイル失敗", "int value = ;", "int other;",
     "この番号の条件は単独での失敗。Aだけで初期化式が欠けており、分割では修復できない。"),
    ("L200", "リンク時の重複定義", "extern const int Limit = 8;\nint main() { return 0; }", "extern const int Limit = 16;",
     "A.o と B.o をリンク。外部定数が重複し、診断行から異なるジャンボ名2個を特定できない。"),
    ("L201", "別ジャンボ間の重複定義", "extern const int Limit = 8;\nint main() { return 0; }", "extern const int Limit = 16;",
     "A・Bを別々のジャンボに取り込み、jumbo_0030.o と jumbo_0038.o をリンク。両方の名前が診断行にあるためL201になる。"),
]


def run(directory, *args):
    return subprocess.run(["clang++-18", "-std=c++17", "-Werror=macro-redefined", *args],
                          cwd=directory, capture_output=True, text=True)


def verify(directory, code, a, b):
    for name, source in [("A", a), ("B", b)]:
        (directory / f"{name}.cpp").write_text(source + "\n")
    a_result, b_result = [run(directory, "-c", f"{name}.cpp", "-o", f"{name}.o") for name in ("A", "B")]
    assert (a_result.returncode == 0) == (code != "C000") and b_result.returncode == 0, code
    if code.startswith("L"):
        objects = ["A.o", "B.o"]
        if code == "L201":
            objects = []
            for name, jumbo in [("A", "jumbo_0030"), ("B", "jumbo_0038")]:
                (directory / f"{jumbo}.cpp").write_text(f'#include "{name}.cpp"\n')
                assert run(directory, "-c", f"{jumbo}.cpp", "-o", f"{jumbo}.o").returncode == 0
                objects.append(f"{jumbo}.o")
        result = run(directory, *objects, "-o", "app")
        lines = result.stderr.splitlines()
        assert result.returncode and any(link_code(line) == "JBH-" + code for line in lines), result.stderr
        return "個別にコンパイル成功 → リンク失敗", next(line for line in lines if link_code(line))
    if code == "C000":
        result = a_result
        outcome = "A単独で失敗・B単独は成功"
    else:
        (directory / "jumbo.cpp").write_text('#include "A.cpp"\n#include "B.cpp"\n')
        result = run(directory, "-c", "jumbo.cpp", "-o", "jumbo.o")
        outcome = "単独は両方成功 → A+Bで失敗"
    assert result.returncode and "JBH-" + code in compile_codes(result.stderr, 1 if code == "C000" else 2), result.stderr
    return outcome, next(line for line in result.stderr.splitlines() if "error:" in line)


def predictions(directory, code):
    a, b = (directory / name for name in ("A.cpp", "B.cpp"))
    groups = ((a,), (b,)) if code.startswith("L") else ((a,),) if code == "C000" else ((a, b),)
    light = "検出" if not CandidateLinkScreen([], macro_errors=True).allows(groups) else "通過"
    checker = Checker(["clang++-18", "-std=c++17", "-Werror=macro-redefined"])
    try:
        checker.prepare([a, b])
    except PreparationError:
        if code != "C000":
            raise
        return light, "単独解析で失敗", "単独解析で失敗"
    if code.startswith("L"):
        return light, "対象外", "重複を検出" if predict(groups)["collisions"] else "通過"
    indexed = FastChecker(checker, macro_errors=True)
    base = indexed.check_status([a, b])
    indexed.contexts = ContextIndex(checker)
    extended = indexed.check_status([a, b])
    return light, "検出" if base == "fail" else "通過", "検出" if extended == "fail" else "通過"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--reuse-diagnostics', action='store_true',
                        help='retain recorded diagnostics for identical inputs; run only standalone preparation and predictions')
    args = parser.parse_args()
    path = ROOT / "reports/diagnostic-examples.html"
    recorded = {}
    if args.reuse_diagnostics:
        for code, body in re.findall(r'<tr id="(.*?)">(.*?)</tr>', path.read_text(encoding='utf-8'), re.S):
            sources = re.findall(r'<td><pre>(.*?)</pre></td>', body, re.S)
            outcome = re.search(r'<td><b>(.*?)</b>', body)
            diagnostic = re.search(r'</summary><pre>(.*?)</pre>', body, re.S)
            recorded[code] = tuple(map(unescape, [*sources, outcome[1], diagnostic[1]]))
    rows = []
    for code, title, a, b, reason in CASES:
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            if args.reuse_diagnostics:
                old_a, old_b, outcome, diagnostic = recorded[code]
                if (old_a, old_b) != (a, b):
                    raise ValueError(f'{code}: recorded inputs differ')
                for name, source in [('A.cpp', a), ('B.cpp', b)]:
                    (directory / name).write_text(source + '\n')
            else:
                outcome, diagnostic = verify(directory, code, a, b)
            light, indexed, extended = predictions(directory, code)
        rows.append(f'<tr id="{code}"><th scope="row"><a href="#{code}">JBH-{code}</a><br>{escape(title)}</th>'
                    f'<td><pre>{escape(a)}</pre></td><td><pre>{escape(b)}</pre></td>'
                    f'<td>{light}</td><td>{indexed}</td><td>{extended}</td><td><b>{outcome}</b><p>{escape(reason)}</p><details><summary>実測した診断</summary>'
                    f'<pre>{escape(diagnostic)}</pre></details></td></tr>')
    page = """<!doctype html><html lang="ja"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>ジャンボビルドの診断コードと再現例</title>
<style>*{box-sizing:border-box}body{font:16px/1.65 system-ui,sans-serif;color:#172e3a;background:#f7f9fa;margin:0}
main{max-width:1540px;margin:auto;padding:24px}h1{line-height:1.25}section{overflow-x:auto}table{border-collapse:collapse;background:white;width:100%}
th,td{padding:12px;border:1px solid #cbd7dc;text-align:left;vertical-align:top}thead th{background:#193b47;color:white}
tbody th{min-width:155px}td:last-child{min-width:270px}pre{font:14px/1.5 monospace;margin:0;white-space:pre-wrap;overflow-wrap:anywhere}
td pre{min-width:180px}a,summary{color:#07596a}summary{cursor:pointer}p{margin:.4em 0 1em}tr:target{background:#fff6cf}
@media print{main{padding:0}tr{break-inside:avoid}body,pre{font-size:10pt}}</style><main>
<h1>ジャンボビルドの診断コードと再現例</h1>
<p>各列は独立したファイルの全文。C101～C117とC199は、A.cpp・B.cppを単独でコンパイルした後、A.cpp → B.cpp の順で
#include したジャンボをコンパイルした。C000は単独失敗、L200・L201はオブジェクトをリンクする段階の例。</p>
<p>実測条件はLinux x86-64、Clang 18、C++17、-Werror=macro-redefined。
他のコンパイラでは診断・分類が異なる場合がある。各行の「実測した診断」で代表の診断行を確認できる。</p>
<p>簡易判定の3列はこの行の具体例に対する実測。軽量検査は焼きなましのソース検査（--repair-link-risk）、
Clang索引は単独ASTを準備した --checker indexed、条件付き索引は --prepare-contexts を追加した結果。後者のリンク行は入力グループ間のシンボル検査による。
「検出」は候補の実コンパイル・リンク前に棄却、「通過」はこの失敗を見逃したことを表す。
L200・L201で軽量検査が検出するのは外部定義の重複リスクで、番号は実ログで決まる。
コード全体の対応範囲は<a href="../USAGE.md#コンパイル時とリンク時の診断コード">使い方の一覧</a>を参照。</p>
<section><table><thead><tr><th>診断コード</th><th>A.cpp</th><th>B.cpp</th><th>軽量検査</th><th>Clang索引</th><th>条件付き索引</th><th>結果と原因</th></tr></thead><tbody>"""
    path = ROOT / "reports/diagnostic-examples.html"
    path.write_text(page + "\n".join(rows) + "</tbody></table></section></main></html>\n", encoding="utf-8")


if __name__ == "__main__":
    main()
