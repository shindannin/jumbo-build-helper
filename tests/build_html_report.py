"""Build a self-contained, offline HTML snapshot from differential JSON reports."""
from __future__ import annotations

import argparse
from html import escape
import json
from pathlib import Path
import re

from cases import CASES

ROOT = Path(__file__).resolve().parents[1]
REASONS = {
    'macro-expanded declaration': '宣言がマクロで生成されているため、合体後の宣言を単独解析から確定できません。',
    'name lookup in expressions may change after merging': '関数呼び出しなどの参照先が、合体により変化する可能性があります。現在は影響しない呼び出しも保留しています。',
    'inline namespace lookup': 'inline名前空間を含む名前探索に未対応です。',
    'static assertion can depend on the merged context': 'static_assertの条件が合体後も成立するか再評価していません。',
    'context-dependent predefined macro': '__INCLUDE_LEVEL__など、合体すると値が変わり得る定義済みマクロがあります。',
    'pragma state may cross source boundaries': 'pragmaの状態が次のファイルへ引き継がれる影響を追跡していません。',
    'macro-based include': 'マクロを使ったインクルード先の変化に未対応です。',
    'alias and tag name interaction': '型別名とタグ名の相互作用に未対応です。',
    'tag and ordinary name interaction': '型名と変数・関数などの同名宣言が共存・隠蔽する規則を完全には判定していません。',
    'anonymous namespace and enclosing name lookup': '無名名前空間と、それを囲む名前空間の同名識別子による曖昧さを完全には判定していません。',
    'explicit C++ language linkage': '明示的なC++リンケージと他の宣言との整合性判定に未対応です。',
    'return type alias needs canonical type resolution': '戻り値の型別名を同一の型へ正規化する処理に未対応です。',
}
DECLARATIONS = {
    'ClassTemplateDecl': 'クラステンプレート', 'FunctionTemplateDecl': '関数テンプレート',
    'UsingDirectiveDecl': 'using指令', 'UsingDecl': 'using宣言',
    'NamespaceAliasDecl': '名前空間の別名', 'StaticAssertDecl': 'static_assert',
}
COLLISIONS = {
    'function redefinition': '関数の再定義', 'variable redefinition': '変数の再定義',
    'type redefinition': '型の再定義', 'incompatible function declarations': '互換性のない関数宣言',
    'incompatible variable declarations': '互換性のない変数宣言',
    'repeated default argument': 'デフォルト引数の重複',
    'inconsistent constexpr declaration': 'constexpr宣言の不一致',
    'external declaration followed by static declaration': '外部リンケージの宣言後にstaticを指定',
    'C-linkage functions cannot overload': 'Cリンケージの関数はオーバーロード不可',
    'incompatible type aliases': '型別名の不一致', 'incompatible tag declarations': '型宣言の種類・基底型の不一致',
    'namespace and another declaration use the same name': '名前空間と別の宣言が同名',
    'different declaration kinds use the same name': '同名で宣言の種類が衝突',
}


def translated(reason: str) -> str:
    if reason in REASONS:
        return REASONS[reason]
    if reason.startswith('macro influence from previous source:'):
        return '前のソースで定義・解除したマクロが、後のソースに影響する可能性があります。'
    if reason.startswith('different headers share include guard:'):
        return '異なるヘッダーが同じインクルードガードを使い、後のヘッダーが読み飛ばされる可能性があります。'
    if reason.startswith('unsupported declaration:'):
        kind = reason.split(':', 1)[1].strip()
        return DECLARATIONS.get(kind, kind) + 'の判定に未対応です。'
    for english, japanese in COLLISIONS.items():
        if english in reason:
            return japanese + 'を検出しました。'
    return '抽出した情報のみでは確定できません。下の原文を参照してください。'


def category(name: str) -> str:
    for keys, label in [
        (('macro', 'preprocessor'), 'マクロ / プリプロセッサ'),
        (('header', 'include_guard'), 'ヘッダー / インクルードガード'),
        (('pack_', 'static_assert'), 'pragma / コンパイル時条件'),
        (('template',), 'テンプレート'),
        (('namespace', 'anonymous'), '名前空間 / 名前探索'),
        (('alias', 'typedef'), '型別名'),
        (('enum', 'class', 'struct', 'union', 'tag_', 'type_', 'forward_'), '型 / 前方宣言'),
        (('linkage',), '言語リンケージ'),
        (('variable', 'thread_local'), '変数'),
        (('comment', 'string', 'unicode', 'empty'), '字句 / 特殊入力'),
        (('local', 'lambda'), 'ローカル宣言 / ラムダ'),
    ]:
        if any(key in name for key in keys):
            return label
    return '関数 / 宣言 / 定義'


def display_paths(text: str) -> str:
    text = re.sub(r'/tmp/jbh case [^/]+/', '', text)
    return re.sub(r'/tmp/jbh-compile-[^/]+/', 'generated/', text)


def source_block(name: str, source: str) -> str:
    return f'<section class="source"><h3>{escape(name)}</h3><pre><code>{escape(source) or "// 空のファイル"}</code></pre></section>'


def make_card(index: int, case, versions: dict[str, dict]) -> str:
    first = next(iter(versions.values()))['cases'][index]
    sources = {'a.cpp': case.a, 'b.cpp': case.b}
    if case.c is not None:
        sources['c.cpp'] = case.c
    order = list(sources)
    if first['direction'] == 'reverse':
        order.reverse()
    direction = '正順' if first['direction'] == 'forward' else '逆順'
    group = '\n'.join(f'#include "{name}"' for name in order)
    label = {'pass': '成功', 'fail': '失敗', 'unknown': '不明'}
    pred, actual = first['prediction']['status'], first['compiler']['status']
    result = 'error' if actual not in {'pass', 'fail'} else 'unknown' if pred == 'unknown' else 'match' if pred == actual else 'wrong'
    search = '\n'.join([case.name, category(case.name), *sources.values(), *case.headers.values(),
                        *(translated(r) for data in versions.values() for r in data['cases'][index]['prediction']['reasons'])])
    panels = []
    for vi, (name, data) in enumerate(versions.items()):
        row = data['cases'][index]
        reasons = row['prediction']['reasons']
        content = ''.join(f'<div class="reason"><p>{escape(translated(reason))}</p><p class="original">{escape(display_paths(reason))}</p></div>' for reason in reasons)
        if not reasons:
            content = '<p>対応済みのチェックでは衝突を検出しませんでした。コンパイル成功の保証ではありません。</p>'
        diag = row['compiler']['diagnostics'] or 'コンパイラからの診断出力はありません。'
        diag = '\n'.join(line.rstrip() for line in diag.splitlines())
        timing = f"簡易判定 {row['prediction']['elapsed_seconds'] * 1000:.3f} ms / 実コンパイル {row['compiler']['seconds'] * 1000:.3f} ms"
        panels.append(f'<section data-version="{escape(name)}" {"hidden" if vi else ""}><h3>判定理由 · {escape(name)}</h3>{content}<p class="timing">{timing}</p><details class="diagnostics"><summary>実コンパイラの診断を開く</summary><pre>{escape(display_paths(diag))}</pre></details></section>')
    return f'''<article class="case" id="case-{index + 1}" data-search="{escape(search, quote=True)}">
<details><summary>
<span class="title"><span class="name">{index + 1:03d}. {escape(case.name)}</span><span class="category">{escape(category(case.name))} · {direction}</span></span>
<span class="order">{escape(' → '.join(order))}</span>
<span class="badge prediction {pred}" data-label="簡易予測" aria-label="簡易予測：{label.get(pred, pred)}">{label.get(pred, pred)}</span>
<span class="badge actual {actual}" data-label="実コンパイラ" aria-label="実コンパイラ：{label.get(actual, actual)}">{label.get(actual, actual)}</span>
<span class="badge outcome {result}">{ {'unknown':'不明','match':'一致','wrong':'誤判定','error':'実行エラー'}[result] }</span>
</summary><div class="case-body"><h3>生成するジャンボファイル</h3><pre><code>{escape(group)}</code></pre>
<div class="sources">{''.join(source_block(name, sources[name]) for name in order)}</div>
{('<h3>関連ヘッダー</h3><div class="sources">' + ''.join(source_block(name, text) for name, text in case.headers.items()) + '</div>') if case.headers else ''}
{''.join(panels)}</div></details></article>'''


def build(versions: dict[str, dict], template: str) -> str:
    fixtures = {case.name: case for case in CASES}
    rows = next(iter(versions.values()))['cases']
    keys = [(r['name'], r['direction']) for r in rows]
    if len(set(keys)) != len(keys):
        raise ValueError('duplicate case/direction in report')
    for name, data in versions.items():
        other = {(r['name'], r['direction']): r for r in data['cases']}
        if set(other) != set(keys):
            raise ValueError(f'{name}: compared reports must contain the same cases')
        data['cases'] = [other[key] for key in keys]
    cards = ''.join(make_card(index, fixtures[row['name']], versions) for index, row in enumerate(rows))
    # Keep diagnostics and code out of JSON: they are already escaped HTML.
    compact = {'versions': {name: {**{key: data[key] for key in ['summary', 'analyzer', 'compiler']},
                    'cases': [{'name': r['name'], 'direction': r['direction'],
                               'prediction': {'status': r['prediction']['status'], 'reasons': r['prediction']['reasons']},
                               'compiler': {'status': r['compiler']['status']}} for r in data['cases']]}
                    for name, data in versions.items()}}
    substitutions = {
        'CASES': cards,
        'FIXTURE_COUNT': str(len({r['name'] for r in rows})),
        'ROW_COUNT': str(len(rows)),
        'COMPILER_OPTIONS': ''.join(f'<option value="{escape(name, quote=True)}">{escape(name)}</option>' for name in versions),
        'DATA': json.dumps(compact, ensure_ascii=False).replace('<', '\\u003c').replace('>', '\\u003e').replace('&', '\\u0026'),
    }
    return re.sub(r'@@(CASES|COMPILER_OPTIONS|DATA|FIXTURE_COUNT|ROW_COUNT)@@', lambda match: substitutions[match.group(1)], template)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--clang18', type=Path, default=ROOT / 'out/differential.json')
    parser.add_argument('--clang14', type=Path, default=ROOT / 'out/clang14.json')
    parser.add_argument('--output', type=Path, default=ROOT / 'reports/cases.html')
    args = parser.parse_args()
    versions = {'Clang 18': json.loads(args.clang18.read_text()), 'Clang 14': json.loads(args.clang14.read_text())}
    html = build(versions, (Path(__file__).with_name('report_template.html')).read_text())
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(html)
    print(f'{args.output}: {len(next(iter(versions.values()))["cases"])} rows, {len(html.encode()):,} bytes')


if __name__ == '__main__':
    main()
