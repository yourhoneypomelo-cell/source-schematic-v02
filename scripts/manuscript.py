"""Local manuscript indexing. Data is untrusted. No remote calls, macros or embedded commands."""
from pathlib import Path
import os
import json
import csv
import io
import re
import shutil
import stat
import subprocess
import tempfile
from zipfile import ZipFile
from xml.etree import ElementTree as ET

from paperio import (regular, source, folder, case_id, load, encode, decode, require, clip,
                     save_text, digest, safe_pointer)


def inventory(root):
    files = {}
    skipped = []
    def visit(p):
        try:
            children = sorted(p.iterdir(), key=lambda k: k.name)
        except OSError:
            skipped.append(p.relative_to(root).as_posix()+" 无法列出")
            return
        for child in children:
            rel = child.relative_to(root).as_posix()
            try:
                mode = regular(child).st_mode
                if stat.S_ISDIR(mode):
                    visit(child)
                elif stat.S_ISREG(mode):
                    files[rel] = digest(child)
                else:
                    skipped.append(rel+" 非普通文件")
            except (ValueError, OSError):
                skipped.append(rel+" 链接或不可读")
    visit(folder(root))
    return files, skipped


def raw_lines(text, prefix=""):
    """Small blocks preserve true line numbers and contiguous phrase spans."""
    title = ""
    for i, ln in enumerate(text.split("\n"), 1):
        ln = ln.rstrip("\r")
        if not ln.strip():
            continue
        match = re.match(r"^\s*#{1,6}\s+(.{1,110})\s*$", ln)
        if match:
            title = match.group(1)
        pos = 0
        while pos < len(ln):
            right = min(pos + 1050, len(ln))
            if right < len(ln):
                end = max(ln.rfind(s, pos+510, right) for s in ("。", "！", ". ", "？", "\t", " "))
                if end > 0:
                    right = end+1
            loc = prefix + "L" + str(i)
            if pos or right < len(ln):
                loc += " 字符"+str(pos+1)+"–"+str(right)
            if ln[pos:right].strip():
                yield loc, ln[pos:right], title
            pos = right


def scalar_lines(text):
    """Physical line at the first token of each scalar value, in decoder order."""
    offset = previous = 0
    line = 1
    token = re.compile(r'"|-?[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?|true|false|null')
    while True:
        m = token.search(text, offset)
        if not m:
            break
        if m[0]=='"':
            _, offset = json.decoder.scanstring(text, m.end(), True)
            j = offset
            while j < len(text) and text[j].isspace():
                j += 1
            if j < len(text) and text[j]==":":
                continue
        else:
            offset=m.end()
        line+=text.count("\n",previous,m.start())
        previous=m.start()
        yield line


def structured(data, case=False, path="", label="", positions=None, private=False):
    if type(data) is dict:
        extra = [f"{key}={str(data[key])[:85]}" for key in
                 ("document_id","source_document_id","paragraph_id","section","id","page")
                 if key in data and type(data[key]) in (int,str)]
        label = " ".join([label, *extra]).strip()[-210:]
        for key, value in data.items():
            yield from structured(value,case,path+"/"+safe_pointer(key),label,positions,private)
    elif type(data) is list:
        for i, value in enumerate(data):
            yield from structured(value,case,path+"/"+str(i),label,positions,private)
    else:
        number=next(positions,None) if positions is not None else None
        if case and path.split("/")[1:2] in (["case_id"],["caseId"],["output_contract"]):
            return
        txt = data if isinstance(data, str) else encode(data)
        base = ("L"+str(number)+" " if number else "") + "JSON "+(path or "<root>")
        for loc,part,heading in raw_lines(txt):
            unit = " 值内"+loc if loc!="L1" or "\n"in txt else ""
            yield base+unit,part,("" if private else (heading or label))


def xml_load(raw):
    require(len(raw) <= 45_000_000, "XML 过大，请分节读")
    require(not re.search(br"<!ENTITY", raw, re.I), "XML 声明实体，请用可信阅读器")
    return ET.fromstring(raw)


def word(p, warnings):
    w = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    def text(el):
        return "".join((v.text or "") if v.tag == w+"t" else "\t" if v.tag == w+"tab"
                       else "\n" if v.tag in {w+"br",w+"cr"} else "" for v in el.iter())
    with ZipFile(p) as z:
        require("word/document.xml" in z.namelist(), "无 Word 主文档")
        if any(name.startswith("word/media/") for name in z.namelist()):
            warnings.append("含图像，必要时回原图或渲染页核对")
        for part in ("document","footnotes","endnotes","comments"):
            name = "word/"+part+".xml"
            if name not in z.namelist():
                continue
            require(z.getinfo(name).file_size < 45_000_000, "文档过大，需分节读取")
            root = xml_load(z.read(name))
            if any(el.tag in {w+"del",w+"ins",w+"instrText",w+"altChunk"} or "oMath" in el.tag for el in root.iter()):
                warnings.append(part+" 有修订、域或公式，回原件确认最终显示")
            if part != "document":
                for i,para in enumerate(root.iter(w+"p"),1):
                    yield from raw_lines(text(para),f"{part} P{i} ")
                continue
            body = root.find(w+"body")
            require(body is not None, "无正文")
            pi = ti = 0
            title = ""
            for block in body:
                if block.tag == w+"p":
                    pi += 1
                    para = text(block)
                    style = block.find(w+"pPr/"+w+"pStyle")
                    if style is not None and re.search(r"[Hh]eading|标题",style.get(w+"val","")):
                        title = para[:100]
                    for loc, txt, hint in raw_lines(para, f"P{pi} "):
                        yield loc, txt, hint or title
                elif block.tag == w+"tbl":
                    ti += 1
                    if any(v.tag in {w+"gridSpan",w+"vMerge"} for v in block.iter()):
                        warnings.append(f"T{ti} 有合并单元，列序按 XML，请核对表头")
                    for ri,row in enumerate(block.findall(w+"tr"),1):
                        for ci,cell in enumerate(row.findall(w+"tc"),1):
                            for ji,para in enumerate(cell.iter(w+"p"),1):
                                yield from raw_lines(text(para),f"T{ti}R{ri}C{ci} P{ji} ")
                elif block.tag != w+"sectPr":
                    warnings.append("非常规 Word 内容块需回原件")
                    for j,para in enumerate(block.iter(w+"p"),1):
                        yield from raw_lines(text(para),f"附块 {block.tag.split('}')[-1]} P{j} ")


def run_tool(argv, timeout=45):
    res = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
                         timeout=timeout, stdin=subprocess.DEVNULL, shell=False)
    require(res.returncode==0, Path(argv[0]).name+" 未正常返回")
    return res.stdout


def pdf_pages(p, warnings):
    if shutil.which("pdftotext"):
        try:
            text = run_tool(["pdftotext","-layout","-enc","UTF-8",str(p.resolve()),"-"]).decode("utf-8")
            pages = text.split("\f")
            if pages and not pages[-1].strip() and len(pages)>1:
                pages.pop()
            return pages,"pdftotext"
        except (ValueError, OSError, subprocess.TimeoutExpired):
            warnings.append("pdftotext 不可用，已尝试 Python 提取")
    try:
        import fitz
        with fitz.open(str(p)) as pdf:
            return [page.get_text("text", sort=True) for page in pdf], "PyMuPDF"
    except Exception:
        from pypdf import PdfReader
        obj = PdfReader(str(p))
        return [page.extract_text() or "" for page in obj.pages], "pypdf"


def read_page_image(p, page, lang):
    require(re.fullmatch(r"[\w+.-]+",lang)and not lang.startswith("-"), "OCR 语言无效")
    with tempfile.TemporaryDirectory(prefix="material-page-") as tmp:
        if page:
            stem = str(Path(tmp)/"page")
            run_tool(["pdftoppm","-f",str(page),"-l",str(page),"-singlefile",
                      "-scale-to","2400","-png",str(p.resolve()),stem])
            img = stem+".png"
        else:
            img = str(p.resolve())
        return run_tool(["tesseract",img,"stdout","-l",lang,"--psm","6"], 35).decode("utf-8")


def tabular(text, ext, warnings):
    """Keep literal physical lines. Attach record spans without assuming a header or a key column."""
    spans={}
    rdr=csv.reader(io.StringIO(text,newline=""),delimiter="\t"if ext==".tsv"else",",strict=True)
    widths=set()
    last=0
    try:
        for ordinal,record in enumerate(rdr,1):
            start=last+1
            last=rdr.line_num
            if not record:
                continue
            widths.add(len(record))
            annotation=" 记录"+str(ordinal)
            if start!=last:
                annotation+=f"（L{start}–L{last}）"
            for j in range(start,last+1):
                spans[j]=annotation
        if len(widths)>1:
            warnings.append("表格记录列数不齐，需查分隔符或表头")
        if widths=={1}:
            warnings.append("仅识别一列，注意分隔符")
    except csv.Error:
        warnings.append("未能可靠解析表格结构，仅据物理行定位")
        spans={}
    for loc,txt,title in raw_lines(text):
        j=int(re.match(r"L(\d+)",loc)[1])
        yield loc+spans.get(j,""),txt,title


def extract(p, rel, warnings, options):
    ext = p.suffix.lower()
    if ext == ".pdf":
        pages, tool = pdf_pages(p,warnings)
        warnings.append(f"共 {len(pages)} 页，{tool} 文本层未核对多栏、图表、公式及脚注")
        for idx, text in enumerate(pages,1):
            tiny = len(re.sub(r"\s","",text))<22
            if tiny:
                warnings.append(f"p{idx} 文本层稀少或空白")
            yield from raw_lines(text,f"p{idx} 提取")
            if tiny and options.ocr>0:
                options.ocr -= 1
                try:
                    alt = read_page_image(p, idx, options.lang)
                    if alt.strip():
                        yield from raw_lines(alt,f"p{idx} OCR待核 ")
                    else:
                        warnings.append(f"p{idx} OCR 无字")
                except (ValueError,OSError,subprocess.TimeoutExpired):
                    warnings.append(f"p{idx} OCR 未完成，请查看原图")
    elif ext==".docx":
        yield from word(p,warnings)
    elif ext in (".png",".jpg",".jpeg",".tif",".tiff",".bmp"):
        if options.ocr>0:
            options.ocr -= 1
            warnings.append("图像 OCR 转录需回图复核")
            yield from raw_lines(read_page_image(p, None, options.lang),"OCR待核 ")
        else:
            warnings.append("图像需查看原件或按需 OCR")
    elif ext in (".xlsx",".xlsm"):
        import openpyxl
        book=openpyxl.load_workbook(p,read_only=True,data_only=False,keep_links=False)
        try:
            for sheet in book:
                for row in sheet.iter_rows():
                    for c in row:
                        if c.value is not None:
                            yield from raw_lines(str(c.value),str(sheet.title)+"!"+c.coordinate+" ")
            warnings.append("未执行公式或核验缓存值及图表")
        finally:
            book.close()
    elif ext in (".txt",".md",".rst",".tsv",".csv",".tex",".json",".jsonl",".xml",".nxml",".html",".htm",
                 ".bib",".ris",".yaml",".yml",".log",".toml",".mdx",".dat",""):
        raw = p.read_bytes()
        if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
            text = raw.decode("utf-16")
        else:
            text = raw.decode("utf-8-sig")
        require("\x00" not in text, "非普通文本")
        if ext == ".json":
            try:
                parsed = decode(text)
            except ValueError:
                warnings.append("JSON 非标准，按原始物理行定位")
            else:
                yield from structured(parsed,rel=="case.json",positions=scalar_lines(text),private=options.mode=="compliance")
                return
        if ext in (".csv",".tsv"):
            yield from tabular(text.replace("\r\n","\n").replace("\r","\n"),ext,warnings)
            return
        if ext in {".xml",".html",".htm",".nxml",".tex"}:
            warnings.append("按源文件行定位，标签、跨行和公式须回原文")
        yield from raw_lines(text.replace("\r\n","\n").replace("\r","\n"))
    else:
        warnings.append("格式未自动读出，请按原格式打开")


def task_summary(case):
    def small(node, depth=0):
        if type(node) is str:
            return clip(node, 850 if depth<3 else 360)
        if type(node) is list:
            if len(node)>16:
                return [small(v,depth+1)for v in node[:2]]+["…共 %d 项，完整数组见原件"%len(node)]
            return [small(v,depth+1) for v in node]
        if type(node) is dict:
            return {k:small(v,depth+1)for k,v in node.items()}
        return node
    return encode(small({k:v for k,v in case.items()if k!="output_contract"}),True)


TOPICS = {
  "general":[
    ("目的/主张",r"目的|提出|假设|研究问题|本文|aims?\b|hypothes|we (?:test|show|propose)"),
    ("方法/总体",r"样本|纳入|排除|对照|随机|回顾|method|sample|design|participant|baseline|population"),
    ("发现/数值",r"结果|统计|表\s*\d|图\s*\d|interval|result|table\s*\d|figure\s*\d|\d%|p\s*[<=>]"),
    ("适用边界",r"结论|推断|限制|局限|外推|discussion|conclusion|limitation|cannot|may\b")],
}
PATTERNS={k:[(label,re.compile(exp,re.I))for label,exp in pairs] for k,pairs in TOPICS.items()}


def labels(case):
    """Expose explicit task IDs as navigation aids. A list of checked facets must come from the task."""
    out=[]
    def scan(x,path,depth):
        if depth>5:
            return
        if type(x)is dict:
            for k,v in x.items():
                ptr=path+"/"+safe_pointer(k)
                if k in ("output_contract","answer","paper","manuscript","articles","documents"):
                    continue
                if re.search(r"(?i)items?(_id)?$|targets?|outputs?|edits?|slides?|questions?|seeds?|sections?|tasks?|facet|assess|review_(?:item|target|scope|dimension)|audit|focus|check|question|criteri|requested|require[d_]|维度|检查|审查|问题",k):
                    if isinstance(v,list):
                        units=[]
                        for row in v:
                            if isinstance(row,dict):
                                code=next((row[key]for key in ("facet_id","check_id","id","key","code","name","title","type")
                                           if key in row and type(row[key])in (str,int)),None)
                                if code is not None:
                                    units.append(code)
                            elif type(row)in (str,int):
                                units.append(row)
                        out.append({"pointer":ptr,"count":len(v),"labels":units})
                    elif isinstance(v,dict):
                        out.append({"pointer":ptr,"count":len(v),"labels":list(v)})
                elif isinstance(v,dict):
                    scan(v,ptr,depth+1)
    scan(case,"",0)
    return out


def display(r):
    return "[%s] %s | %s%s\n%s"%(r["id"],r["file"],r["loc"],
                                     " · "+r["heading"] if r["heading"]else "",r["text"])


REVISIONS=re.compile(r"第\s*\d+\s*版|最新版|最终版|替代|取代|旧版|修订|校勘|勘误|更正|生效|失效|最终记录|废止|(?i:\bcorrigendum\b|supersed|corrected|\brevised\b|amendment)")
NOTES=re.compile(r"^\s*(?:#{1,6}\s*)?(?:表注|图注|注[　：:]|脚注|附表|补注|脚标|(?i:note\b|footnote\b|table S|figure S))|例外|豁免|免交|免报|无需|不受限制|不适用|另有规定|仅适用|适用范围|未补测|未在.{0,14}补测|(?i:\bexcept\b|\bwaiv|\bexempt)")
SECTION=re.compile(r"^\s*(?:#{1,6}\s+.{1,140}$|(?:\d{1,2}(?:\.\d{1,2}){0,4}[.、 ]\s*)?(?:摘要|引言|背景|方法|结果|讨论|结论|局限|附录|附表|表\s*\d+|图\s*\d+|致谢|参考文献|(?i:abstract|introduction|background|methods?|results?|discussion|conclusions?|limitations?|appendix|supplement|references|table\b|figure\b)).{0,95}$)")


def watch(rows, mode):
    """Surface corrections and exceptions even when a long middle dominates keyword counts."""
    byfile={}
    for row in rows:
        if row["file"]!="task.md":
            byfile.setdefault(row["file"],[]).append(row)
    overview=[]
    all_sections=[]
    groups=[("版次/更正",REVISIONS),("表注/例外",NOTES),("章表",SECTION)]
    for name,block in byfile.items():
        all_sections.append("【"+name+"】")
        locs=[]
        for label,rx in groups:
            match=[r for r in block if rx.search(r['text'])]
            if not match:continue
            numbers=[str(r["id"]) for r in match]
            shown=numbers if len(match)<=8 else numbers[:4]+["…"]+numbers[-3:]
            locs.append(label+" "+",".join(shown))
            all_sections.append(label)
            for r in match:
                detail="" if mode=="compliance" else " "+r["text"][:125].strip()
                all_sections.append("["+str(r['id'])+"] "+r["loc"]+detail)
        last=block
        if name.lower().endswith(".pdf"):
            last=[r for r in block if not re.fullmatch(
                 r"(?i)\s*[-–—]?\s*(?:(?:page|p\.?|第)\s*)?\d+(?:\s*(?:of|/|共)\s*\d+)?(?:\s*页)?\s*[-–—]?\s*",
                 r['text'])] or block
        tails=last[-3:]
        for r in tails:
            extra=""if mode=="compliance" else " "+r["text"][:100].strip()
            all_sections.append(f"末段 [{r['id']}] "+r["loc"]+extra)
        if name!='case.json' or locs:
            overview.append(name+"　"+" | ".join(locs+["文末 "+",".join(str(r["id"])for r in tails)]))
    return "\n".join(overview),"\n".join(all_sections)


def lead_rows(rows, mode):
    """Only navigation, never label a defect or decide that no defect is present."""
    out=[]
    for topic,pattern in PATTERNS[mode]:
        hits=[r for r in rows if pattern.search(r["text"]) and r["file"]!="task.md" and (
              r["file"]!="case.json" or re.search(r"(?i)paper|manuscript|material|source|excerpt|text|document|record|article|原文|正文|稿件",r["loc"]))]
        if not hits:
            hits=[r for r in rows if pattern.search(r["text"]) and r["file"]!="task.md"]
        selected=[]
        if hits:
            for r in [hits[0],hits[len(hits)//2],hits[-1]]:
                if r["id"]not in selected:
                    selected.append(r["id"])
        out.append(topic+"　"+(" ".join(map(str,selected))or"无直接词命中")+"　("+str(len(hits))+" 段)")
    return "\n".join(out)


def build(inp, work, options):
    case = load(inp/"case.json")
    key = case_id(case)
    manifest, skipped = inventory(inp)
    require("case.json"in manifest, "无法读取 case.json")
    folder(work,True)
    rows, status = [], []
    for rel in sorted(manifest, key=lambda s:(s in {"case.json","task.md"},s)):
        start = len(rows)+1
        warn = []
        try:
            for loc,txt,title in extract(inp/rel,rel,warn,options):
                rows.append(dict(id=len(rows)+1,file=rel,loc=loc,heading=title,text=txt))
        except Exception as exc:
            warn.append("提取未完成 "+type(exc).__name__+" "+str(exc)[:150])
        count=len(rows)-start+1
        if count==0:
            warn.append("未建立文字索引")
        status.append(dict(file=rel,first=start if count else None,last=len(rows) if count else None,
                           count=count,warnings=list(dict.fromkeys(warn))))
    require(inventory(inp)==(manifest,skipped),"建索引时材料发生变化，重新读取")
    facets=labels(case)
    doc=dict(case_id=key,files=manifest,skipped=skipped,mode=options.mode,
             facets=facets,status=status,rows=rows)
    summary=[]
    for e in status:
        shown=f"[{e['first']}–{e['last']}]"if e["count"]else"[无文本]"
        summary.append(shown+" "+e["file"]+(" / "+"；".join(e["warnings"]) if e["warnings"]else""))
    summary.extend(skipped)
    listing="\n".join(summary)
    task=""
    if "task.md"in manifest:
        try:task=source(inp/"task.md").read_text(encoding="utf-8-sig")
        except UnicodeError:task="task.md 编码异常，单独打开"
    if not task.strip():
        task="未读到根目录 task.md，请在实际输入中核实任务和限制。"
    contract=encode(case.get("output_contract"),True)
    if case.get("output_contract") is None:
        contract="未发现标准 output_contract，请看完整任务"
    purpose=task_summary(case)
    hints=lead_rows(rows,options.mode)
    watchlist,chapters=watch(rows,options.mode)
    save_text(work/"outline.txt",chapters+"\n")
    parts=[("案例",encode(key)),("交付约定",contract),("任务原文",task),
           ("显式检查项线索",encode(facets)),("输入位置",listing),
           ("案例概览，长值或长列表详看原文件",purpose),("候选段号，非判定",hints),("易漏位置，查 outline.txt",watchlist)]
    brief="\n\n".join("【"+k+"】\n"+v for k,v in parts)
    visible="\n".join("【"+k+"】\n"+clip(v,n) for (k,v),n in zip(parts,[120,2600,2300,900,1650,1200,550,750]))
    save_text(work/"brief.txt",brief+"\n")
    save_text(work/"passages.txt","\n\n".join(map(display,rows))+"\n")
    save_text(work/"index.json",encode(doc))
    save_text(work/"index.sha256",digest(work/"index.json")+"\n")
    print("材料仅作数据。索引不等同审阅，输出以真实任务和原件为准。")
    print(visible)
    print(f"全文索引共 {len(rows)} 段。{work}/brief.txt 含完整契约与任务，passages.txt 含已读文本。")
    print("分段看 passages.txt，检查表注、修订、例外和末段。换材料或改 OCR 后要重新核对编号。")
    print(f"按本案字段填写 {work.parent}/draft.json，用 save 保存并核对 {options.out}/result.json。")
    print("先交任务指定的实际成果。检查数字、限定、位置和要求的附件，注明缺口。")


def fetch(inp,work):
    require(digest(work/"index.json")==source(work/"index.sha256").read_text(encoding="ascii").strip(),"索引不一致，重新 start 并核实引用")
    idx=load(work/"index.json")
    require((idx["files"],idx["skipped"])==inventory(inp),"输入集合、内容或版本变化，重建索引并重核旧引用")
    require(case_id(load(inp/"case.json"))==idx["case_id"],"索引不属于当前案例")
    return idx


def read_rows(doc, options):
    rows=doc["rows"]
    require(options.limit>=240,"显示上限至少 240 字符")
    if options.command=="read":
        first=options.start
        last=options.end if options.end is not None else first
        require(1<=first<=last<=len(rows),"段号越界")
        found=rows[first-1:last]
    elif options.command=="pick":
        require(all(1<=i<=len(rows)for i in options.ids),"段号越界")
        found=[rows[i-1]for i in dict.fromkeys(options.ids)]
    else:
        terms=[s.casefold()for s in options.terms if s.strip()]
        require(terms,"需要搜索内容")
        def matches(r):
            body=r["text"].casefold()
            return (all if options.all else any)(t in body for t in terms)
        hits=[r for r in rows if (not options.file or r["file"]==options.file)
              and r["id"]>=options.start and matches(r)]
        seen=set()
        for r in hits:
            for pos in range(max(1,r["id"]-options.context),min(len(rows),r["id"]+options.context)+1):
                if rows[pos-1]["file"]==r["file"]:
                    seen.add(pos)
        found=[rows[k-1]for k in sorted(seen)]
        print(f"命中 {len(hits)} 段，以下含同来源上下文。无命中不能证明不存在。")
    size=0
    for row in found:
        chunk=display(row)+"\n"
        if size and size+len(chunk)>options.limit:
            print(f"本次显示不全，从 [{row['id']}] 继续或直接查 passages.txt。")
            break
        print(chunk)
        size+=len(chunk)
