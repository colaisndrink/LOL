"""Build a fresh portable release; never removes previous build files."""
from datetime import datetime
from pathlib import Path
import hashlib
import html
import json
import platform
import shutil
import subprocess
import sys
import zipfile


ROOT = Path(__file__).resolve().parent


def render_manual(text):
    blocks = []
    for line in text.splitlines():
        if not line.strip():
            continue
        escaped = html.escape(line)
        if line.startswith('# '):
            blocks.append('<h1>' + escaped[2:] + '</h1>')
        elif line.startswith('## '):
            blocks.append('<h2>' + escaped[3:] + '</h2>')
        elif line.startswith('| ---'):
            continue
        elif line.startswith('|'):
            cells = [html.escape(c.strip()) for c in line.strip('|').split('|')]
            blocks.append('<p class="faq"><strong>' + cells[0] + '</strong><br>' + cells[1] + '</p>')
        else:
            parts = escaped.split('**')
            escaped = ''.join(('<strong>' if i % 2 else '</strong>') + p if i else p
                              for i, p in enumerate(parts))
            blocks.append('<p>' + escaped + '</p>')
    return ('<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>LoL 桌面助手使用说明</title><style>'
            'body{max-width:900px;margin:40px auto;padding:0 24px;font:16px/1.8 "Microsoft YaHei",sans-serif;color:#243047}'
            'h1{font-size:30px}h2{margin-top:36px;border-bottom:1px solid #ccd5df;padding-bottom:8px}'
            '.faq{padding:12px;background:#f4f6f9;border-radius:6px}'
            '@media print{body{margin:0;font-size:11pt}.faq{break-inside:avoid}}'
            '</style><body>' + '\n'.join(blocks) + '</body></html>')


def main():
    if sys.platform != 'win32' or platform.architecture()[0] != '64bit':
        raise SystemExit('Build using 64-bit Python on Windows.')
    stamp = datetime.now().strftime('%Y%m%d-%H%M%S')
    work = ROOT / 'build' / stamp
    output = ROOT / 'dist' / ('LoL-Desktop-Windows-x64-' + stamp)
    work.mkdir(parents=True, exist_ok=False)
    output.mkdir(parents=True, exist_ok=False)
    subprocess.run([sys.executable, '-m', 'unittest', 'discover', '-s', 'tests'], cwd=ROOT, check=True)
    subprocess.run([sys.executable, '-m', 'PyInstaller', '--noconfirm', '--windowed', '--onedir',
                    '--name', 'LoL助手', '--distpath', str(output), '--workpath', str(work / 'work'),
                    '--specpath', str(work), str(ROOT / 'packaging_entry.py')], cwd=ROOT, check=True)
    bundle = output / 'LoL助手'
    manual = (ROOT / '使用说明.md').read_text(encoding='utf-8')
    shutil.copy2(ROOT / '使用说明.md', bundle / '使用说明.md')
    (bundle / '使用说明.html').write_text(render_manual(manual), encoding='utf-8')
    (bundle / '先读我.txt').write_text('先完整解压，再双击 LoL助手.exe。\n无需安装 Python。请保留 _internal 文件夹。\n使用前先登录英雄联盟客户端。详细步骤见 使用说明.html。\n', encoding='utf-8-sig')
    notices = bundle / 'licenses'
    notices.mkdir()
    for path in (ROOT / 'packaging-licenses').glob('*.txt'):
        shutil.copy2(path, notices / path.name)
    for name, path in [('Python-LICENSE.txt', Path(sys.base_prefix) / 'LICENSE.txt'),
                       ('Tcl-license.txt', Path(sys.base_prefix) / 'tcl' / 'tcl8.6' / 'license.terms'),
                       ('Tk-license.txt', Path(sys.base_prefix) / 'tcl' / 'tk8.6' / 'license.terms')]:
        if path.is_file():
            shutil.copy2(path, notices / name)
    for required in ('Python-LICENSE.txt', 'Tcl-license.txt', 'Tk-license.txt'):
        if not (notices / required).is_file():
            raise RuntimeError(f'Missing bundled runtime license: {required}')
    result_path = work / 'self-test.json'
    subprocess.run([str(bundle / 'LoL助手.exe'), '--self-test', str(result_path)],
                   cwd=work, timeout=60, check=True)
    result = json.loads(result_path.read_text(encoding='utf-8'))
    if not result.get('ok') or not result.get('frozen'):
        raise RuntimeError('Frozen application self-test failed')
    import PyInstaller
    (bundle / '版本信息.txt').write_text(
        f'LoL Desktop 分享版\nBuild: {stamp}\nWindows x64\nPython {platform.python_version()}\n'
        f'PyInstaller {PyInstaller.__version__}\nOffline bundle self-test: passed\n'
        'Real League client / live match verification: not performed for this release\n', encoding='utf-8-sig')
    archive = output.with_suffix('.zip')
    with zipfile.ZipFile(archive, 'x', zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(bundle.rglob('*')):
            if path.is_file():
                zf.write(path, path.relative_to(output))
    with zipfile.ZipFile(archive) as zf:
        if zf.testzip() is not None:
            raise RuntimeError('ZIP integrity check failed')
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    archive.with_suffix('.sha256.txt').write_text(f'{digest}  {archive.name}\n', encoding='utf-8')
    print(f'Release: {archive}\nSHA256: {digest}', flush=True)


if __name__ == '__main__':
    main()
