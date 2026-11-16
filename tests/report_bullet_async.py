"""Publish measured async experiment and compressed counterexamples."""
import gzip
import html
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    report = json.loads((ROOT / 'out/bullet-async.json').read_text())
    result = report['result']
    assert all(r['status'] == 'pass' for r in report['final_recheck'])
    dest = ROOT / 'reports'
    (dest / 'bullet-async.json').write_text(json.dumps(report, indent=2))
    raw = Path(report['failure_log']).read_bytes()
    (dest / 'bullet-false-passes.jsonl.gz').write_bytes(gzip.compress(raw, mtime=0))
    failures = [json.loads(line) for line in raw.splitlines()]
    rows = [
        ('対象', 'BulletCollision 全97 cpp / Bullet 3.25'),
        ('解析・確認コンパイル並列数', '8 / 8'),
        ('実測最大同時コンパイル数', result['peak_active_compiles']),
        ('初回解析の実時間', f"{report['preparation_wall_seconds']:.3f} 秒"),
        ('索引構築', f"{report['index_seconds']:.3f} 秒"),
        ('初期97グループ確認', f"{result['baseline_seconds']:.3f} 秒"),
        ('探索時間', f"{result['search_seconds']:.3f} 秒"),
        ('探索終了後の確認待ち', f"{result['drain_seconds']:.3f} 秒"),
        ('最良グループ数', result['best_group_count']),
        ('近傍試行数', result['stats']['attempted']),
        ('悪化受理数', result['stats']['accepted_worse']),
        ('コンパイル中の近傍試行数', result['stats']['iterations_while_compiling']),
        ('簡易判定回数 / 合計時間', f"{result['stats']['quick_calls']} / {result['quick_seconds']:.3f} 秒"),
        ('確認コンパイル回数（初期確認込み）', result['compile_calls']),
        ('簡易成功・実コンパイル失敗', len(failures)),
        ('最終再コンパイル', f"全{len(report['final_recheck'])}グループ成功"),
        ('実験全体の実時間', f"{report['experiment_wall_seconds']:.3f} 秒"),
    ]
    note = ('同じ97ソース・同じコンパイル条件で、前回の逐次版は初回解析434.592秒、'
            '探索90.795秒で179試行・34グループだった。今回も単独97グループから開始し、'
            '評価はグループ数のみ、seed 0、指数冷却1.442695→0.02、上限90秒・100,000試行・'
            '500コンパイル。非同期の完了順により結果は変動する。元のCMake順では1グループの'
            '成功解が既知だが、その順序を初期解として渡していない。順序によってヘッダー内の'
            '再定義エラーが発生する。コンパイルのみの検証で、リンク・実行は未検証。')
    md = '# Bullet 8並列・非同期焼きなまし実験\n\n' + note + '\n\n|項目|測定値|\n|---|---|\n'
    md += ''.join(f'|{k}|{v}|\n' for k, v in rows)
    md += '\n確認済みベスト履歴: ' + ' → '.join(str(e['groups']) for e in result['trajectory']) + '\n'
    md += ('\n再現: `python3 tests/run_bullet_async.py`、`python3 tests/report_bullet_async.py`。'
           '前回と同じ `.tmp/external/bullet3` の固定コミットが必要。\n\n'
           f"固定コミット: `{report['revision']}`。コンパイラ: `clang++`、C++17、`-O0`。\n\n"
           '誤判定データは `reports/bullet-false-passes.jsonl.gz` に保存。展開して'
           '`tests/replay_false_passes.py` に渡すと修正前後の回帰評価ができる。'
           '主ソース全文は記録するが、依存ヘッダーはハッシュのみ。再現には同じ環境が必要。\n')
    (ROOT / 'tests/BULLET_ASYNC_RESULTS.md').write_text(md)
    body = '<h1>Bullet：8並列の非同期焼きなまし</h1><p>' + html.escape(note) + '</p><table>'
    body += ''.join(f'<tr><th>{html.escape(k)}</th><td>{html.escape(str(v))}</td></tr>' for k, v in rows) + '</table>'
    body += '<h2>確認済みベストの履歴</h2><pre>' + html.escape(json.dumps(result['trajectory'], indent=2)) + '</pre>'
    body += '<h2>簡易判定が見逃したケース</h2><p>各ケースのソース順とコンパイラ診断。警告だけでなくエラーで失敗しています。</p>'
    for i, item in enumerate(failures, 1):
        sources = '\n'.join(item['sources'])
        body += f'<details><summary>ケース{i}：{len(item["sources"])}ファイル</summary><pre>' + html.escape(sources + '\n\n' + item['actual']['diagnostics']) + '</pre></details>'
    page = '<!doctype html><html lang="ja"><meta charset="utf-8"><title>Bullet 8並列実験</title><style>body{font:16px sans-serif;max-width:1100px;margin:32px auto;padding:16px;line-height:1.7}table{border-collapse:collapse}th,td{border:1px solid #ccc;padding:6px 16px;text-align:left}pre{white-space:pre-wrap;overflow-wrap:anywhere;font-size:12px}details{margin:16px 0}</style>' + body + '</html>'
    (dest / 'bullet-async.html').write_text(page)


if __name__ == '__main__':
    main()
