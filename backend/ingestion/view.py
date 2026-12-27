"""
Build data/chunks.html, an offline viewer for the parsed chunks.
Run from backend/:  python -m ingestion.view
"""
import json

from .run_scraper import DATA

HTML = r"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Chunk viewer</title><style>
:root{color-scheme:light dark;--line:#8884;--soft:#8881;--accent:#b3203f}
@media(prefers-color-scheme:dark){:root{--accent:#ff8fa3}}
*{box-sizing:border-box}body{margin:0;font:16px/1.5 system-ui,sans-serif;display:grid;grid-template-columns:340px 1fr;height:100vh}
aside{border-right:1px solid var(--line);display:flex;flex-direction:column;min-height:0}
.controls{padding:12px;display:grid;gap:8px;border-bottom:1px solid var(--line)}
input,select,button{font:inherit;font-size:15px;padding:6px 8px;border:1px solid var(--line);border-radius:6px;background:transparent;color:inherit;width:100%}
option{color:#000;background:#fff}button{cursor:pointer}button:hover{background:var(--soft)}
#list{overflow:auto;flex:1}#list button{display:block;border:0;border-bottom:1px solid var(--line);border-radius:0;text-align:left}
#list button.on{background:var(--soft);box-shadow:inset 3px 0 var(--accent)}small{opacity:.7}
main{overflow:auto;padding:20px 28px}h1{font-size:22px;margin:0}a{color:var(--accent);overflow-wrap:anywhere}
article{border:1px solid var(--line);border-radius:8px;margin:14px 0;max-width:820px}
article.flag{border-color:var(--accent)}header{display:flex;gap:12px;align-items:center;padding:8px 12px;background:var(--soft)}
header b{flex:1}header button{width:auto;padding:2px 10px}pre{white-space:pre-wrap;font:inherit;margin:0;padding:12px}
mark{background:#ffd54a;color:#000}@media(max-width:800px){body{grid-template-columns:1fr;grid-template-rows:45vh 1fr}}
</style></head><body><aside><div class="controls">
<input id="q" type="search" placeholder="Search chunk text or URL" aria-label="Search">
<select id="cat" aria-label="Site section"></select>
<select id="kind" aria-label="Filter"><option value="">All chunks</option><option value="short">Pages with a chunk under 100 characters</option>
<option value="long">Pages with a chunk over 1,300 characters</option><option value="alias">Pages merged with another URL</option><option value="nodate">Pages without a date</option><option value="flag">Flagged by me</option></select>
<button id="random">Random page</button><button id="copy">Copy flagged chunks (0)</button><small id="count"></small></div><div id="list"></div></aside>
<main id="main"></main><script id="data" type="application/json">__DATA__</script><script>
const data=JSON.parse(document.getElementById('data').textContent),chunks=data.chunks,$=id=>document.getElementById(id);
const body=c=>c.text.slice(c.text.indexOf('\n')+1),head=c=>c.text.split('\n',1)[0];
const pages=new Map(data.pages.map(p=>[p.url,{...p,chunks:[]}]));for(const c of chunks)for(const u of [c.url,...c.url_aliases])pages.get(u)?.chunks.push(c)
let flags=new Set();try{flags=new Set(JSON.parse(localStorage.getItem('chunkflags')||'[]'))}catch{}
let shown=[],current=null;
const el=(t,text,cls)=>{const e=document.createElement(t);if(text!=null)e.textContent=text;if(cls)e.className=cls;return e};
$('cat').append(new Option('All six site sections',''),...[...new Set(chunks.map(c=>c.category))].sort().map(c=>new Option(c,c)));
const tests={short:c=>body(c).length<100,long:c=>body(c).length>1300,alias:c=>c.url_aliases.length,nodate:(c,p)=>!p.last_updated,flag:c=>flags.has(c.vector_id)};
function filter(){const q=$('q').value.trim().toLowerCase(),cat=$('cat').value,t=tests[$('kind').value];
 shown=[...pages.values()].filter(p=>(!cat||p.category===cat)&&(!t||p.chunks.some(c=>t(c,p)))&&(!q||p.url.toLowerCase().includes(q)||p.chunks.some(c=>c.text.toLowerCase().includes(q))));
 $('count').textContent=shown.length+' of '+pages.size+' pages'+(shown.length>300?', first 300 listed':'');
 $('list').replaceChildren(...shown.slice(0,300).map(p=>{const b=el('button',p.title+' ');b.append(el('small',p.chunks.length+' chunks'));b.dataset.url=p.url;b.onclick=()=>show(p);return b}));mark()}
function mark(){for(const b of $('list').children)b.classList.toggle('on',current&&b.dataset.url===current.url);$('copy').textContent='Copy flagged chunks ('+flags.size+')'}
function highlighted(text){const pre=el('pre'),q=$('q').value.trim().toLowerCase();if(!q){pre.textContent=text;return pre}
 let i=0,j;const low=text.toLowerCase();while((j=low.indexOf(q,i))>-1){pre.append(text.slice(i,j),el('mark',text.slice(j,j+q.length)));i=j+q.length}pre.append(text.slice(i));return pre}
function show(p){current=p;const m=$('main'),a=el('a','Open the live page');a.href=p.url;a.target='_blank';a.rel='noreferrer';
 const info=el('p');info.append(a,el('br'),el('small',p.url),el('br'),el('small','Updated '+(p.last_updated||'unknown')+', '+p.chunks.length+' chunks'));
 m.replaceChildren(el('h1',p.title),info,...p.chunks.map(c=>{const art=el('article'),h=el('header'),f=el('button');
  const paint=()=>{const on=flags.has(c.vector_id);f.textContent=on?'Unflag':'Flag';art.classList.toggle('flag',on)};
  f.onclick=()=>{flags.has(c.vector_id)?flags.delete(c.vector_id):flags.add(c.vector_id);try{localStorage.setItem('chunkflags',JSON.stringify([...flags]))}catch{}paint();mark()};paint();
  h.append(el('b',head(c)),el('small',body(c).length+' chars'),f);art.append(h,highlighted(body(c)));
  if(c.url_aliases.length){const s=el('small','Shared by: '+[c.url,...c.url_aliases].join(', '));s.style.cssText='display:block;padding:0 12px 12px;overflow-wrap:anywhere';art.append(s)}return art}));
 m.scrollTop=0;const hit=m.querySelector('mark');if(hit)hit.scrollIntoView({block:'center'});mark()}
$('random').onclick=()=>shown.length&&show(shown[Math.floor(Math.random()*shown.length)]);
$('copy').onclick=async()=>{const t=chunks.filter(c=>flags.has(c.vector_id)).map(c=>c.url+'\n'+c.text).join('\n\n---\n\n');
 try{await navigator.clipboard.writeText(t);$('copy').textContent='Copied '+flags.size}catch{const a=el('textarea',t);a.style.cssText='width:100%;height:60vh';$('main').replaceChildren(el('h1','Select all and copy'),a);a.select()}};
$('kind').onchange=$('cat').onchange=filter;let timer;$('q').oninput=()=>{clearTimeout(timer);timer=setTimeout(filter,200)};
filter();if(shown.length)show(shown[0]);
</script></body></html>"""


def load(name: str, fields: tuple[str, ...]) -> list[dict]:
    with open(DATA / name, encoding="utf-8") as f:
        return [{k: row.get(k) for k in fields} for row in map(json.loads, f)]


def main() -> None:
    data = {"chunks": load("chunks.jsonl", ("vector_id", "text", "url", "url_aliases", "category")),
            "pages": load("scraped_pages.jsonl", ("url", "title", "last_updated", "category"))}
    out = DATA / "chunks.html"
    payload = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c")
    out.write_text(HTML.replace("__DATA__", payload), encoding="utf-8")
    print(f"{len(data['chunks'])} chunks. Open: file://{out}")


if __name__ == "__main__":
    main()
