"""Create an editable SVG from a reviewed relationship table. No network or third-party modules."""
import argparse,math,os,re,shutil,subprocess,sys,unicodedata
from pathlib import Path
from decimal import Decimal
from xml.etree import ElementTree as ET
sys.dont_write_bytecode=True
from paperio import require,load,folder,save_text,encode
NS='http://www.w3.org/2000/svg'
ET.register_namespace('',NS)
def element(root,tag,**attrs):
    return ET.SubElement(root,'{'+NS+'}'+tag,{k.replace('_','-'):str(v) for k,v in attrs.items()})
def txt(parent,x,y,word,size=17,anchor='middle',weight='normal',fill='#162f44'):
    t=element(parent,'text',x=x,y=y,font_size=size,text_anchor=anchor,font_weight=weight,fill=fill)
    t.text=word
def units_for(value):
    return sum(2 if unicodedata.east_asian_width(c)in 'WFA' else 1 for c in value)
def linewrap(value,limit):
    buf='';units=0;lines=[]
    for token in re.findall(r'[a-zA-Z0-9_./%+-]+|\s+|.',value):
        size=units_for(token)
        if units+size>limit or '\n'in token:
            if buf.strip():lines.append(buf.strip())
            buf='';units=0
        require(size<=limit,'标识太长，请加宽节点或分行')
        if not buf and not token.strip():continue
        buf+=token;units+=size
    if buf.strip():lines.append(buf.strip())
    return lines
def check_id(v):
    s=v.get('id')
    require(type(s)is str and re.fullmatch(r'[A-Za-z0-9_.:-]+',s),'图元 id 应为不含空格的稳定短标识，可另存原始编号')
    return s
def point(v):
    require(type(v)in (list,tuple) and len(v)==2 and all(type(k)in(float,int,Decimal)and math.isfinite(k) for k in v),'需要两个有限坐标')
    return tuple(float(k) if isinstance(k,Decimal) else k for k in v)
def font_stack(plan,issues):
    # Some SVG exporters only use the first family even when a fallback is listed.
    chosen=plan.get('font_family','')
    require(isinstance(chosen,str)and (not chosen or re.fullmatch(r'[\w .-]+',chosen.strip())),'font_family 只填一个已安装的字体族名')
    fallback='Noto Sans CJK SC, Microsoft YaHei, sans-serif'
    if chosen:return chosen.strip()+', '+fallback
    texts=[plan.get('title',''),plan.get('legend','')]+[p.get('label','')for p in plan['nodes']+plan.get('edges',[])]
    if not any(re.search(r'[\u3000-\u303f\u3400-\u9fff\uff00-\uffef]',str(s))for s in texts):
        return fallback
    found=[]
    if sys.platform=='win32':
        root=Path(os.environ.get('WINDIR') or os.environ.get('SystemRoot') or (Path(sys.executable).anchor+'Windows'))/'Fonts'
        found=[name for file,name in [('msyh.ttc','Microsoft YaHei'),('msyh.ttf','Microsoft YaHei'),('simhei.ttf','SimHei'),('simsun.ttc','SimSun')]if (root/file).is_file()]
    elif sys.platform=='darwin'and Path('/System/Library/Fonts/PingFang.ttc').is_file():
        found=['PingFang SC']
    fc=shutil.which('fc-list')
    if not found and fc:
        try:
            scan=subprocess.run([fc,':lang=zh-cn','--format=%{family}\n'],capture_output=True,encoding='utf8',errors='replace',timeout=4)
            installed={n.strip()for line in scan.stdout.splitlines()for n in line.split(',')if re.fullmatch(r'[\w .-]+',n.strip())}
            preferred=['Noto Sans CJK SC','Noto Sans SC','Source Han Sans SC','WenQuanYi Micro Hei','WenQuanYi Zen Hei','Droid Sans Fallback','Noto Serif CJK SC','AR PL UMing CN']
            found=[f for f in preferred if f in installed] or sorted(installed)
        except (OSError,subprocess.TimeoutExpired):pass
    if found:return ', '.join(dict.fromkeys([found[0],*fallback.split(', ')]))
    issues.append('未确认可用中文字体。使用候选字体栈，请给 font_family 指定本机中文字体并检查导出图是否缺字。')
    return fallback
def figures(plan,dest):
    palette={'blue':('#ddecfb','#205996'),'teal':('#daf2ee','#11695d'),'gold':('#fff1ca','#8b5514'),'coral':('#fce4df','#983c38'),'slate':('#e9edf1','#455260')}
    values=plan.get('nodes',[]);links=plan.get('edges',[])
    require(type(values)is list and values and type(links)is list,'需要非空节点表以及可选关系表')
    nodes={check_id(n):n for n in values};require(len(nodes)==len(values),'节点 id 重复')
    box={};lines={};issues=[];width=int(plan.get('node_width',242))
    require(145<=width<=1200,'node_width 超出有效范围')
    for k,n in nodes.items():
        label=n.get('label')
        require(isinstance(label,str)and label.strip(),'节点缺少标签')
        require(n.get('tone','blue')in palette,'未知 tone')
        ll=linewrap(label,int((width-32)/10.4));height=max(84,36+len(ll)*23)
        lines[k]=ll
        if 'xy'in n:x,y=point(n['xy'])
        else:
            col,row=point(n['cell']);x=38+col*(width+114);y=95+row*158
        require(x>=0 and y>=0,'图元超出画布原点')
        if y<75:issues.append('复核标题区域 '+k)
        for z,(l,t,r,b)in box.items():
            require(r<=x or l>=x+width or b<=y or t>=y+height,'节点重叠 '+k+' / '+z)
        box[k]=(x,y,x+width,y+height)
        if not n.get('source'):issues.append('请回查节点来源 '+k)
    w=max(int(plan.get('width',0)),max(t[2]for t in box.values())+48,460)
    h=max(int(plan.get('height',0)),max(t[3]for t in box.values())+78)
    require(w<=16000 and h<=16000 and w*h<=48000000,'请拆分画板或缩小布局')
    fonts=font_stack(plan,issues)
    svg=ET.Element('{'+NS+'}svg',{'width':str(w),'height':str(h),'viewBox':f'0 0 {w} {h}','font-family':fonts})
    title=plan.get('title','')
    element(svg,'title').text=title
    element(svg,'rect',x=0,y=0,width=w,height=h,fill='white')
    txt(svg,36,44,title,24,'start','bold')
    if units_for(title)>(w-60)/14:issues.append('标题可能超出画布')
    strokes=element(svg,'g',id='relations')
    node_layer=element(svg,'g',id='objects')
    annotations=element(svg,'g',id='labels')
    def port(key,side):
        x,y,r,b=box[key];cx=(x+r)/2;cy=(y+b)/2
        return dict(R=(r,cy),L=(x,cy),B=(cx,b),T=(cx,y))[side]
    def cap(parent,a,b,typ,stroke):
        x,y=b;vx=x-a[0];vy=y-a[1];d=math.hypot(vx,vy)
        require(d>0,'边端点退化')
        vx/=d;vy/=d;nx=-vy;ny=vx
        if typ=='bar':
            element(parent,'line',x1=x-9*nx,y1=y-9*ny,x2=x+9*nx,y2=y+9*ny,stroke=stroke,stroke_width=4)
        else:
            points=[b,(x-12*vx+6*nx,y-12*vy+6*ny),(x-12*vx-6*nx,y-12*vy-6*ny)]
            element(parent,'polygon',points=' '.join(f'{p:.2f},{q:.2f}'for p,q in points),fill=stroke)
    used=set()
    for num,e in enumerate(links,1):
        a=e['from'];b=e['to'];require(a in nodes and b in nodes,'关系端点不存在')
        typ=e.get('end','arrow')
        require(typ in ('arrow','bar','line','both'),'未知端点语义')
        if a==b:require(e.get('via')and e.get('ports'),'自环需要拐点和端口')
        k=e.get('id','edge'+str(num))
        require(k not in used and isinstance(k,str)and re.fullmatch('[A-Za-z0-9_.:-]+',k),'边标识无效或重复')
        used.add(k)
        if box[a][2]<=box[b][0]:sides='RL'
        elif box[b][2]<=box[a][0]:sides='LR'
        else:sides='BT' if box[a][3]<=box[b][1] else 'TB'
        sides=e.get('ports',sides)
        require(re.fullmatch('[LTRB]{2}',sides),'ports 需给两个端口')
        p=port(a,sides[0]);q=port(b,sides[1])
        mid=[point(v) for v in e.get('via',[])]
        if not mid and p[0]!=q[0] and p[1]!=q[1]:
            cx=(p[0]+q[0])/2;cy=(p[1]+q[1])/2
            mid=[(cx,p[1]),(cx,q[1])] if sides[0]in 'LR' else [(p[0],cy),(q[0],cy)]
        path=[p]+mid+[q]
        require(all(0<=x<=w and 0<=y<=h for x,y in path),'拐点位于画布外')
        for u,v in zip(path,path[1:]):
            require(u!=v,'连续拐点重复')
            for j,(l,t,r,bt)in box.items():
                # Intersect the open rectangle with the edge segment.
                lo=0;hi=1
                for origin,direction,minv,maxv in [(u[0],v[0]-u[0],l+0.1,r-0.1),(u[1],v[1]-u[1],t+0.1,bt-0.1)]:
                    if direction==0:
                        if not minv<origin<maxv:hi=-1
                    else:
                        t1,t2=sorted(((minv-origin)/direction,(maxv-origin)/direction))
                        lo=max(lo,t1);hi=min(hi,t2)
                if hi>lo:issues.append(k+' 穿过 '+j+'，请设 via')
        if typ=='bar':
            # Leave a visible gap so the node border cannot conceal the stop bar.
            u,v=path[-2:];offset=min(0.5,8/math.dist(u,v))
            path[-1]=tuple(b+(a-b)*offset for a,b in zip(u,v))
        stroke='#943931' if typ=='bar'else '#37566d'
        g=element(strokes,'g',id='rel-'+k)
        element(g,'title').text=e.get('source','')
        element(g,'polyline',points=' '.join(f'{x},{y}'for x,y in path),stroke=stroke,stroke_width=2.2,stroke_linejoin='round',fill='none',stroke_dasharray='6 5'if e.get('dashed')else'none')
        if typ!='line':cap(g,path[-2],path[-1],typ,stroke)
        if typ=='both':cap(g,path[1],path[0],'arrow',stroke)
        if not e.get('source'):issues.append('请回查边来源 '+k)
        label=e.get('label')
        if label:
            u,v=max(zip(path,path[1:]),key=lambda pair:math.dist(*pair))
            lx,ly=(u[0]+v[0])/2,(u[1]+v[1])/2
            anchor='middle'
            if 'label_xy'in e:
                lx,ly=point(e['label_xy'])
            elif abs(u[1]-v[1])>abs(u[0]-v[0]):
                anchor='start'if lx<w/2 else 'end'
                lx+=10 if anchor=='start' else -10
                ly+=5
            else:
                ly-=10
            txt(annotations,lx,ly,label,14,anchor=anchor,fill=stroke)
            if units_for(label)>12:issues.append(k+' 长标注需目视复核')
    for k,n in nodes.items():
        l,t,r,b=box[k];h1=b-t;cx=(l+r)/2;cy=(t+b)/2
        fill,stroke=palette[n.get('tone','blue')]
        g=element(node_layer,'g',id='obj-'+k)
        element(g,'title').text=n.get('source','')
        rect=element(g,'rect',id='box-'+k,x=l,y=t,width=width,height=h1,rx=16 if n.get('round',True)else 0,stroke=stroke,stroke_width=2,fill=fill)
        for i,v in enumerate(lines[k]):
            txt(g,cx,cy+6+23*(i-(len(lines[k])-1)/2),v,17,weight='bold')
            g[-1].set('id',f'label-{k}-{i+1}')
    legend=plan.get('legend','')
    if legend:txt(svg,36,h-26,legend,15,'start')
    if legend and units_for(legend)>(w-60)/9:issues.append('图例可能超出画布')
    raw=ET.tostring(svg,encoding='unicode')
    reread=ET.fromstring(raw)
    ids=[e.attrib['id']for e in reread.iter()if 'id'in e.attrib]
    require(len(ids)==len(set(ids)),'图元 ID 冲突')
    report=dict(nodes=len(box),edges=len(links),canvas=[w,h],font_family=fonts,warnings=sorted(set(issues)),geometry=box,source_map=plan)
    paths=[dest/'layout.svg',dest/'layout.json',dest/'export.json']
    require(not any(f.exists()or f.is_symlink()for f in paths),'请选新工作目录')
    for p,s in zip(paths,[raw,encode(report,True),encode({'svg':'layout.svg','dpi':int(plan.get('dpi',300))},True)]):
        save_text(p,s+'\n',replace=False)
    ET.parse(paths[0])
    print('nodes',len(box),'edges',len(links),'warnings',len(report['warnings']))
    for issue in report['warnings'][:18]:print(issue)
    print('请打开源图和渲染结果核对含义、缩放、遮挡及编辑要求。')
if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('plan',type=Path);ap.add_argument('destination',type=Path)
    args=ap.parse_args()
    try:figures(load(args.plan),folder(args.destination,True))
    except (ValueError,TypeError,KeyError,OSError,IndexError)as exc:sys.exit('未完成 '+str(exc))
