"""Browse a Music XML export. Never expose locations, account or library IDs."""
import plistlib
import secrets


class Library:
    def __init__(self, path):
        self.loaded = path is not None
        self.rows = []
        if path:
            with path.open('rb') as stream:
                library = plistlib.load(stream)
            for item in library['Tracks'].values():
                if not item.get('Name') or item.get('Video Kind'):
                    continue
                self.rows.append(dict(type='songs',ref=secrets.token_hex(12),available=False,readOnly=True,
                                      title=str(item['Name'])[:240],subtitle=str(item.get('Artist',''))[:960],
                                      duration=max(0,int(item.get('Total Time',0))//1000)))
        self.terms = {}

    def status(self):
        return dict(available=self.loaded,active=False,status='Stopped',
                    hint='本地 XML 资料库 · 只读' if self.loaded else '请通过 --library 选择音乐资料库 XML')

    def call(self, op, args):
        if op == 'music.status':
            return self.status()
        if op == 'music.cancel':
            return
        if op != 'music.collection' or not self.loaded:
            raise ValueError('离线模式仅支持浏览本地音乐资料库')
        kind = args['kind']
        if kind == 'thumbs':
            return dict(code='ok',rows=[])
        offset = args.get('offset',0)
        if kind == 'termPart':
            if not offset:
                self.terms.clear()
                token = secrets.token_hex(12)
                self.terms[token] = []
            else:
                token = args['token']
            if len(self.terms[token]) != offset:
                raise ValueError('请重新搜索')
            self.terms[token].append(args['part'])
            return dict(token=token)
        if kind not in ('songs','find','mine'):
            return dict(code='missing')
        rows = self.rows
        if kind != 'songs':
            query = (''.join(self.terms.pop(args['token'])) if 'token' in args else args['term']).casefold()
            rows = [r for r in rows if query in (r['title']+' '+r['subtitle']).casefold()]
        return dict(code='ok',rows=rows[offset:offset+24],more=offset+24 if offset+24<len(rows) else 0)


# Local adapter interface v1. Construction only reads an explicitly provided file.
API_VERSION = 1
open_local = Library
