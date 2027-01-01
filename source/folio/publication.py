"""Small escaped Markdown vocabulary and portable publication presentation.

No raw HTML, remote images, script, or network fetches. PNG attachments retain
pixel chunks only; filenames and ancillary metadata never enter an edition.
"""
import base64
import binascii
import html
import re
import struct
import zlib

ASSET_REF = re.compile(r'!\[([^\]\n]{0,500})\]\(asset:([a-f0-9]{32})\)')
CLASSIC_CSS = '''body{margin:0;background:#f7f5ef;color:#242d29;font:18px/1.7 Georgia,serif}.page{max-width:780px;width:88%;margin:0 auto;padding:45px 0 65px}.header{border-bottom:2px solid #456958;padding-bottom:26px;margin-bottom:30px}h1{font:normal 44px/1.15 Georgia,serif}h2{font:normal 30px/1.25 Georgia,serif}h3{font-size:22px}.eyebrow,.speaker{font:12px/1.5 "Courier New",monospace;text-transform:uppercase;letter-spacing:1px;color:#456958}.subtitle{font-size:22px}.meta,.small,.footer{font:13px/1.6 Arial,sans-serif}.passage{border-top:1px solid #ccd5cb;padding:24px 0}.prose p{margin:14px 0}.prose{overflow:auto}a{color:#37694e}.aside,.folio-connect,.contents,.related{background:#e9eee5;padding:22px;margin:30px 0}blockquote{border-left:3px solid #8caa96;padding-left:18px;margin-left:0}pre{background:#e9eee5;padding:16px;overflow:auto;font:14px/1.6 "Courier New",monospace}code{font-family:"Courier New",monospace}table{border-collapse:collapse;width:100%;font:15px/1.5 Arial,sans-serif}th,td{padding:10px;text-align:left;border-bottom:1px solid #ccd5cb}img{max-width:100%;height:auto}.caption{font:13px/1.5 Arial,sans-serif}.footer code{display:block;overflow:auto}.footer{border-top:1px solid #ccd5cb;margin-top:40px;padding-top:20px}.download{display:inline-block;margin:8px 14px 8px 0}@media print{body{background:white;color:black}.page{width:auto;max-width:none;padding:0}.download{display:none}a{color:black}pre{white-space:pre-wrap}h1{font-size:32px}}'''
READING_CSS = '''.prose p{margin:1em 0}.prose h2,.prose h3,.prose h4{scroll-margin-top:24px}.prose h2{margin:1.6em 0 .6em}.prose h3{font:normal 24px/1.3 Georgia,serif}.prose blockquote{border-left:3px solid #a18aad;margin:1.4em 0;padding:2px 24px;color:inherit}.prose pre{overflow:auto;background:#ece7ef;padding:22px;border-radius:5px;white-space:pre;font:14px/1.65 ui-monospace,monospace}.prose code{font:14px/1.6 ui-monospace,monospace}.prose p code{background:#ece7ef;padding:2px 5px}.table-wrap{overflow-x:auto}.prose table{width:100%;border-collapse:collapse;font-size:16px}.prose th,.prose td{padding:12px;text-align:left;border-bottom:1px solid #d8cedc}.prose img{display:block;max-width:100%;height:auto;margin:24px auto 8px}.caption{display:block;font-size:13px;color:inherit}.contents,.related{border-top:1px solid #d8cedc;padding:20px 0;margin:28px 0}.contents h2,.related h2{font-size:24px}.contents ul,.related ul{padding-left:20px}.related li{margin:16px 0}.related p{margin:4px 0;font-size:16px}.byline{font-weight:600}.license{margin-top:16px}@media(max-width:520px){h1{overflow-wrap:anywhere}.prose pre{padding:14px}.prose blockquote{padding-left:16px}.prose table{font-size:14px}}@media print{body{background:white!important;color:black!important}main{max-width:none;padding:0}header:before{display:none}h1{font-size:36px}h2,h3{page-break-after:avoid}.passage{break-inside:auto}pre,blockquote,img,tr{break-inside:avoid}a{color:inherit}.prose pre{white-space:pre-wrap}.meta,footer,.subtitle{color:#333!important}}'''
RETRO_CSS = '''body{background:#fff;color:#171717;font:17px/1.65 Georgia,serif}main{max-width:760px}header{border-top:6px solid #171717;border-bottom:2px solid #171717;padding-top:24px}header:before{content:none}h1{font:bold 48px/1.1 Georgia,serif;letter-spacing:-1px}a,.eyebrow,.speaker{color:#123f87}.subtitle,.meta,footer,.small{color:#454545}aside,.folio-connect{background:#f1f1eb;border-radius:0}.folio-connect-action{background:#123f87;border-radius:0}.prose pre,.prose p code{background:#f1f1eb}.prose blockquote{border-color:#171717}@media(max-width:520px){h1{font-size:36px}}'''


def invalid(message):
    from .core import ValidationError
    raise ValidationError(message)


def clean_png(encoded):
    if not isinstance(encoded, str) or len(encoded)>1400000:
        invalid('Choose an image smaller than 1 MiB after resizing.')
    try:
        raw=base64.b64decode(encoded,validate=True)
        if not raw.startswith(b'\x89PNG\r\n\x1a\n'):raise ValueError()
        offset=8;parts=[];ended=False;seen_header=False;seen_data=False
        while offset<len(raw):
            length=struct.unpack('>I',raw[offset:offset+4])[0]
            kind=raw[offset+4:offset+8];data=raw[offset+8:offset+8+length]
            crc=raw[offset+8+length:offset+12+length]
            if len(data)!=length or len(crc)!=4 or zlib.crc32(kind+data)!=struct.unpack('>I',crc)[0]:raise ValueError()
            if not seen_header and kind!=b'IHDR':raise ValueError()
            if kind==b'IHDR':
                if seen_header or length!=13:raise ValueError()
                width,height=struct.unpack('>II',data[:8])
                if not width or not height or width*height>4000000:raise ValueError()
                seen_header=True
            if kind==b'IDAT':seen_data=True
            if kind in (b'IHDR',b'PLTE',b'tRNS',b'IDAT',b'IEND'):
                parts.append(raw[offset:offset+12+length])
            elif kind[:1].isupper():raise ValueError()
            offset+=12+length
            if kind==b'IEND':
                if length or not seen_data or offset!=len(raw):raise ValueError()
                ended=True;break
        if not ended:raise ValueError()
        cleaned=b'\x89PNG\r\n\x1a\n'+b''.join(parts)
        if len(cleaned)>1024*1024:raise ValueError()
        return base64.b64encode(cleaned).decode('ascii')
    except (ValueError,struct.error,binascii.Error):
        invalid('The image must be a valid PNG up to 1 MiB and four million pixels.')


def validate_options(incoming, existing):
    from .core import text, safe_url
    result={}
    for key,default,choices in [('layout','editorial',('editorial','retro')),('html_profile','modern',('modern','classic')),('text_format','plain',('plain','markdown'))]:
        value=incoming.get(key,existing.get(key,default))
        if value not in choices:invalid('Choose a supported publication '+key.replace('_',' ')+'.')
        result[key]=value
    result['description']=text(incoming.get('description',existing.get('description','')),2000)
    result['license']=text(incoming.get('license',existing.get('license','')),500)
    result['contents']=incoming.get('contents',existing.get('contents',False))
    if type(result['contents']) is not bool:invalid('Choose whether to include a contents list.')
    assets=incoming.get('assets',existing.get('assets',{}))
    if not isinstance(assets,dict) or len(assets)>12:invalid('A publication supports up to 12 local images.')
    result['assets']={}
    for ident,asset in assets.items():
        if not re.fullmatch('[a-f0-9]{32}',ident) or not isinstance(asset,dict) or asset.get('mime')!='image/png':invalid('Invalid local image.')
        result['assets'][ident]={'mime':'image/png','data':clean_png(asset.get('data'))}
    related=incoming.get('related',existing.get('related',[]))
    if not isinstance(related,list) or len(related)>6:invalid('Choose up to six related editions.')
    result['related']=[]
    for item in related:
        if not isinstance(item,dict):invalid('Invalid related edition.')
        title=text(item.get('title',''),300);url=safe_url(item.get('url',''))
        result['related'].append({'title':title,'url':url,'description':text(item.get('description',''),2000)})
    return result


def public_options(d, texts):
    result={}
    for key,default in [('layout','editorial'),('html_profile','modern'),('text_format','plain'),('description',''),('license',''),('contents',False),('related',[])]:
        if d.get(key,default)!=default:result[key]=d[key]
    # Only images referenced by included public writing can cross the boundary.
    if d.get('text_format')=='markdown':
        refs={m.group(2) for value in texts for m in ASSET_REF.finditer(value)}
        selected={k:v for k,v in d.get('assets',{}).items() if k in refs}
        if selected:result['assets']=selected
    return result


def inline(value, body, visible=html.escape, embedded=True):
    from .core import safe_url, ValidationError
    tokens=re.compile(r'!\[([^\]\n]{0,500})\]\(asset:([a-f0-9]{32})\)|\[([^\]\n]{1,500})\]\(([^\s()]{1,4096})\)|`([^`\n]{1,2000})`|\*\*([^*\n]{1,2000})\*\*|\*([^*\n]{1,2000})\*')
    parts=[];start=0
    for m in tokens.finditer(value):
        parts.append(visible(value[start:m.start()]));start=m.end()
        if m.group(2):
            ident=m.group(2);asset=body.get('assets',{}).get(ident)
            if asset:
                src='data:image/png;base64,'+asset['data'] if embedded else 'assets/'+ident+'.png'
                parts.append('<img src="'+html.escape(src,quote=True)+'" alt="'+html.escape(m.group(1),quote=True)+'">')
                if m.group(1):parts.append('<span class="caption">'+visible(m.group(1))+'</span>')
            else:parts.append(visible(m.group(0)))
        elif m.group(3):
            url=m.group(4)
            try:url=safe_url(url) if not re.fullmatch('#[a-zA-Z0-9_-]+',url) else url
            except ValidationError:url=''
            parts.append('<a href="'+html.escape(url,quote=True)+'">'+visible(m.group(3))+'</a>' if url else visible(m.group(0)))
        elif m.group(5):parts.append('<code>'+visible(m.group(5))+'</code>')
        elif m.group(6):parts.append('<strong>'+visible(m.group(6))+'</strong>')
        else:parts.append('<em>'+visible(m.group(7))+'</em>')
    parts.append(visible(value[start:]))
    return ''.join(parts)


def rich_text(value, body, prefix, warnings=False, embedded=True):
    from .sensitive import highlighted_text
    visible=highlighted_text if warnings else html.escape
    if body.get('text_format','plain')!='markdown':return '<div class="prose">'+visible(value).replace('\n','<br>')+'</div>',[]
    lines=value.splitlines();out=[];headings=[];i=0
    def fmt(s):return inline(s,body,visible,embedded)
    def boundary(s):return bool(re.match(r'^(#{1,3} |```|> |[-*] |\d+\. )',s))
    while i<len(lines):
        line=lines[i]
        if not line.strip():i+=1;continue
        if line.startswith('```'):
            code=[];i+=1
            while i<len(lines) and not lines[i].startswith('```'):code.append(lines[i]);i+=1
            out.append('<pre><code>'+visible('\n'.join(code))+'</code></pre>');i+=1;continue
        h=re.match(r'^(#{1,3}) (.+)$',line)
        if h:
            ident=prefix+'-h-'+str(len(headings)+1);level=len(h.group(1))+1
            headings.append((ident,h.group(2)));out.append('<h'+str(level)+' id="'+ident+'">'+fmt(h.group(2))+'</h'+str(level)+'>');i+=1;continue
        if line.startswith('> '):
            quote=[]
            while i<len(lines) and lines[i].startswith('> '):quote.append(lines[i][2:]);i+=1
            out.append('<blockquote><p>'+fmt('\n'.join(quote)).replace('\n','<br>')+'</p></blockquote>');continue
        li=re.match(r'^(?:([-*])|\d+\.) (.+)$',line)
        if li:
            tag='ul' if li.group(1) else 'ol';items=[]
            pattern=r'^[-*] (.+)$' if tag=='ul' else r'^\d+\. (.+)$'
            while i<len(lines):
                m=re.match(pattern,lines[i])
                if not m:break
                items.append('<li>'+fmt(m.group(1))+'</li>');i+=1
            out.append('<'+tag+'>'+''.join(items)+'</'+tag+'>');continue
        if '|' in line and i+1<len(lines) and re.fullmatch(r'\s*\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)+\|?\s*',lines[i+1]):
            cells=lambda s:[c.strip() for c in s.strip().strip('|').split('|')]
            columns=cells(line);rows=[];i+=2
            while i<len(lines) and '|' in lines[i] and lines[i].strip():
                row=cells(lines[i]);rows.append('<tr>'+''.join('<td>'+fmt(c)+'</td>' for c in (row+['']*len(columns))[:len(columns)])+'</tr>');i+=1
            out.append('<div class="table-wrap"><table><thead><tr>'+''.join('<th scope="col">'+fmt(c)+'</th>' for c in columns)+'</tr></thead><tbody>'+''.join(rows)+'</tbody></table></div>');continue
        para=[line];i+=1
        while i<len(lines) and lines[i].strip() and not boundary(lines[i]):
            if i+1<len(lines) and '|' in lines[i] and re.match(r'^[\s|:-]+$',lines[i+1]):break
            para.append(lines[i]);i+=1
        out.append('<p>'+fmt('\n'.join(para)).replace('\n','<br>')+'</p>')
    return '<div class="prose">'+''.join(out)+'</div>',headings


def related_html(body, visible=html.escape):
    if not body.get('related'):return ''
    return '<section class="related"><h2>Related editions</h2><ul>'+''.join('<li><a href="'+html.escape(x['url'],quote=True)+'">'+visible(x['title'])+'</a>'+('<p>'+visible(x['description'])+'</p>' if x['description'] else '')+'</li>' for x in body['related'])+'</ul></section>'


def classic_document(document):
    document=document.replace('<!doctype html>','<!DOCTYPE HTML PUBLIC "-//W3C//DTD HTML 4.01//EN" "http://www.w3.org/TR/html4/strict.dtd">')
    document=document.replace('<meta charset="utf-8">','<meta http-equiv="Content-Type" content="text/html; charset=utf-8">')
    document=document.replace('<style>','<style type="text/css">')
    document=re.sub(r'<meta (?:property="[^"]+"|name="viewport"|http-equiv="Content-Security-Policy")[^>]*>','',document)
    document=re.sub(r'\s(?:aria-[\w-]+|role|referrerpolicy)="[^"]*"','',document)
    document=re.sub(r'\sdownload(?=[ >])','',document)
    tags={'main':'page','header':'header','aside':'aside','footer':'footer','section':'section','nav':'contents'}
    def replace(m):
        close,tag,attrs=m.groups()
        if close:return '</div>'
        if 'class="' in attrs:attrs=attrs.replace('class="','class="'+tags[tag]+' ',1)
        else:attrs+=' class="'+tags[tag]+'"'
        return '<div'+attrs+'>'
    return re.sub(r'<(/?)(main|header|aside|footer|section|nav)([^>]*)>',replace,document)
