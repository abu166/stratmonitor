import base64
import re
import zlib
from pathlib import Path

root = Path('.codex-out/r4-fid')
pdf = Path('docs/reference/CRM_Stratplan_plan.pdf').read_bytes()
objects = dict(re.findall(rb'(?ms)^(\d+) 0 obj\s*(.*?)\nendobj', pdf))

def stream(key):
    header, body = objects[key].split(b'\nstream\n', 1)
    length = int(re.search(rb'/Length (\d+)', header)[1])
    data = body[:length]
    if b'ASCII85Decode' in header:
        data = base64.a85decode(data, adobe=True)
    if b'FlateDecode' in header:
        data = zlib.decompress(data)
    return data

def text_content(data):
    token = re.compile(rb'/(\S+)\s+[\d.]+\s+Tf\b|\(((?:\\.|[^\\()])*)\)\s*Tj\b', re.S)
    font = b'F1'
    unknown = {'n': 10,'r':13,'t':9,'b':8,'f':12}
    for m in token.finditer(data):
        if m[1]:
            font = m[1]
        else:
            def escape(m):
                chars=m[1]
                if chars[:1] in b'01234567':
                    return bytes([int(chars,8)])
                return bytes([unknown.get(chars.decode('latin1'),chars[0])])
            raw = re.sub(rb'\\([0-7]{1,3}|.)',escape,m[2])
            if font in cmaps:
                yield ''.join(cmaps[font][b] for b in raw)
            else:
                yield raw.decode('cp1252',errors='replace')

cmaps = {}
for name, key in re.findall(rb'/(F\S+) (\d+) 0 R', objects[b'1']):
    if match := re.search(rb'/ToUnicode (\d+) 0 R', objects[key]):
        cm = stream(match[1])
        entries = re.findall(rb'<([0-9A-F]+)>\s+<([0-9A-F]+)>', cm.split(b'beginbfchar',1)[1])
        cmaps[name] = {int(k,16):bytes.fromhex(v.decode()).decode('utf-16-be') for k,v in entries}

pages = [re.search(rb'/Contents (\d+) 0 R', obj)[1] for obj in objects.values() if re.search(rb'/Type /Page\b',obj)]
with (root/'reference-pdf-extracted.txt').open('w') as out:
    for i, key in enumerate(pages,1):
        print(f'\n=== PDF PAGE {i} ===', file=out)
        for line in text_content(stream(key)):
            if line.strip():
                print(line, file=out)
print(len(pages))
