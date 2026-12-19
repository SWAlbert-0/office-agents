"""Exercise the real editor and exported PDF bytes in a disposable Chrome session."""

from check_editor import run
from check_publication import offline
from pypdf import PdfReader

if __name__ == '__main__':
    outputs = []
    run('sideproof', offline, prepare=outputs.append, team=True)
    for name, included, excluded in [
        ('draft', '复核清单已逐项登记', '仅供内部批注'),
        ('mobile', '手机复核后交给值班组', '复核清单已逐项登记'),
        ('basic', '基础版逐笔复核', '手机复核后交给值班组'),
        ('previous', '窗口受理与渠道复盘', '手机复核后交给值班组'),
    ]:
        pdf = PdfReader(outputs[0] / f'{name}.pdf')
        text = ''.join(''.join(page.extract_text().split()) for page in pdf.pages)
        assert included in text and excluded not in text, name
        print('PASS', name, len(pdf.pages), 'pages, actual PDF text')
